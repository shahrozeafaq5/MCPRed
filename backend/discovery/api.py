"""Run discovery against the bundled fixture and read stored observations."""

import asyncio
import hashlib
import platform
import sqlite3
import sys
from contextlib import contextmanager
from importlib.metadata import PackageNotFoundError, version
from threading import Lock
from typing import Annotated

from fastapi import APIRouter, Body, Depends, HTTPException, Path, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from sqlalchemy import func, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from database import get_db
from discovery import client
from discovery.persistence import persist_discovery_run
from discovery.schemas import (
    DiscoveryPage,
    DiscoveryRunResponse,
    DiscoveryScopeResponse,
    FixtureDiscoveryRequest,
    FixtureDiscoveryResponse,
    ToolProfileResponse,
)
from models import (
    Assessment,
    AssessmentDiscovery,
    DiscoveryIntegrityError,
    DiscoveryRun,
    DiscoveryRunTool,
    DiscoveryScope,
    ToolProfile,
    require_discovery_integrity,
)


router = APIRouter(tags=["discovery"])

# Non-blocking admission, shared by all event loops/threads in this process.
# Never hold this lock using a blocking acquire on the async request thread.
_fixture_discovery_slot = Lock()


def _check_discovery_cancellation():
    task = asyncio.current_task()
    if task is not None and task.cancelling():
        raise asyncio.CancelledError

Database = Annotated[Session, Depends(get_db)]
RecordId = Annotated[int, Path(gt=0, le=2**63 - 1)]
PageLimit = Annotated[int, Query(ge=1, le=100)]
PageOffset = Annotated[int, Query(ge=0, le=10000)]


def _database_error(error):
    if isinstance(error, DiscoveryIntegrityError):
        return HTTPException(status_code=503, detail="Discovery storage migration required. See docs/checkpoint-a-migration.md.")
    if isinstance(error, OperationalError):
        code = getattr(error.orig, "sqlite_errorcode", 0) or 0
        message = str(error.orig).lower()
        if (code & 255) in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED) or any(
            text in message for text in (
                "database is locked", "database table is locked", "database schema is locked", "database is busy",
            )
        ):
            return HTTPException(
                status_code=503,
                detail="Discovery storage is busy",
                headers={"Retry-After": "1"},
            )
    return HTTPException(status_code=500, detail="Discovery storage failed")


@contextmanager
def _read_discovery(db):
    try:
        require_discovery_integrity(db.connection())
        yield
    except HTTPException:
        db.rollback()
        raise
    except Exception as error:
        db.rollback()
        raise _database_error(error) from None


def _run_response(run, scope):
    return DiscoveryRunResponse(
        id=run.id,
        scope_id=run.scope_id,
        discovery_hash=run.discovery_hash,
        server_name=run.server_name,
        server_version=run.server_version,
        protocol_version=run.protocol_version,
        status=run.status,
        limitations=run.limitations,
        tool_count=run.tool_count,
        first_seen_at=run.first_seen_at,
        last_seen_at=run.last_seen_at,
        observation_count=run.observation_count,
        scope=DiscoveryScopeResponse.model_validate(scope),
    )


def _tool_response(profile):
    return ToolProfileResponse(
        id=profile.id,
        scope_id=profile.scope_id,
        profile_hash=profile.profile_hash,
        name=profile.name,
        description=profile.description,
        input_schema=profile.input_schema,
        output_schema=profile.output_schema,
        annotations=profile.annotations,
        schema_hash=profile.schema_hash,
        metadata_hash=profile.metadata_hash,
        parameter_semantics=profile.parameter_semantics,
        unsupported_schema_reasons=profile.unsupported_schema_reasons,
        metadata=profile.tool_metadata,
    )


def _run_rows():
    return select(DiscoveryRun, DiscoveryScope).join(DiscoveryScope, DiscoveryScope.id == DiscoveryRun.scope_id)


def _run_page(db, statement, count_statement, limit, offset):
    total = db.execute(count_statement).scalar_one()
    rows = db.execute(statement.order_by(DiscoveryRun.id.desc()).limit(limit).offset(offset))
    return DiscoveryPage[DiscoveryRunResponse](
        items=[_run_response(run, scope) for run, scope in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


def _fixture_digest():
    return hashlib.sha256(client.SERVER_PATH.read_bytes()).hexdigest()


def _persist_fixture(db, result, digest, environment):
    try:
        try:
            run = persist_discovery_run(
                db,
                result,
                source="controlled_fixture",
                source_fingerprint=digest,
                execution_environment=environment,
                status=result.get("status") if isinstance(result, dict) else None,
            )
        except ValueError:
            raise HTTPException(status_code=502, detail="Fixture returned an invalid discovery result") from None

        scope = db.get(DiscoveryScope, run.scope_id)
        created = run.observation_count == 1
        content = FixtureDiscoveryResponse(**_run_response(run, scope).model_dump(), created=created)
        response = JSONResponse(status_code=201 if created else 200, content=content.model_dump(mode="json"))
        db.commit()
        return response
    except HTTPException:
        db.rollback()
        raise
    except Exception as error:
        db.rollback()
        raise _database_error(error) from None


@router.post(
    "/discovery/fixture",
    response_model=FixtureDiscoveryResponse,
    status_code=201,
    responses={200: {"model": FixtureDiscoveryResponse, "description": "Existing discovery snapshot"}},
)
async def discover_fixture(
    request: Request,
    db: Database,
    fixture: Annotated[FixtureDiscoveryRequest, Body()] = FixtureDiscoveryRequest(),
):
    # FastAPI treats JSON null and an absent optional body alike.
    if await request.body() and await request.json() is None:
        raise HTTPException(status_code=422, detail="Fixture request body must be an empty object")
    if not _fixture_discovery_slot.acquire(blocking=False):
        raise HTTPException(
            status_code=503,
            detail="Fixture discovery is busy",
            headers={"Retry-After": "1"},
        )
    try:
        try:
            environment = {
                "transport": "stdio",
                "fixture": "sample_server.py",
                "python_version": platform.python_version(),
                "mcp_sdk_version": version("mcp"),
                "platform": sys.platform,
            }
        except PackageNotFoundError:
            raise HTTPException(status_code=500, detail="Fixture discovery environment is unavailable") from None
        try:
            digest = await run_in_threadpool(_fixture_digest)
            _check_discovery_cancellation()
            result = await client.discover_tools()
            _check_discovery_cancellation()
            final_digest = await run_in_threadpool(_fixture_digest)
        except client.DiscoveryTimeoutError:
            raise HTTPException(status_code=504, detail="Fixture discovery timed out") from None
        except (client.DiscoveryProtocolError, OSError):
            raise HTTPException(status_code=502, detail="Fixture discovery failed") from None
        if digest != final_digest:
            raise HTTPException(status_code=409, detail="Fixture changed during discovery")
        # Last cancellation boundary before dispatching the synchronous write.
        await asyncio.sleep(0)
        _check_discovery_cancellation()
        return await run_in_threadpool(_persist_fixture, db, result, digest, environment)
    finally:
        _fixture_discovery_slot.release()


@router.get("/discovery/runs", response_model=DiscoveryPage[DiscoveryRunResponse])
def list_discovery_runs(db: Database, limit: PageLimit = 20, offset: PageOffset = 0, artifact_id: int | None = None):
    with _read_discovery(db):
        rows = _run_rows()
        count = select(func.count()).select_from(DiscoveryRun)
        if artifact_id is not None:
            scopes = select(DiscoveryScope.id).where(DiscoveryScope.artifact_id == artifact_id,
                                                     DiscoveryScope.source == "artifact_observation")
            rows = rows.where(DiscoveryRun.scope_id.in_(scopes))
            count = count.where(DiscoveryRun.scope_id.in_(scopes))
        return _run_page(db, rows, count, limit, offset)


@router.get("/discovery/runs/{run_id}", response_model=DiscoveryRunResponse)
def get_discovery_run(run_id: RecordId, db: Database):
    with _read_discovery(db):
        row = db.execute(_run_rows().where(DiscoveryRun.id == run_id)).one_or_none()
        if row is None:
            raise HTTPException(status_code=404, detail="Discovery run not found")
        return _run_response(*row)


@router.get("/discovery/runs/{run_id}/tools", response_model=DiscoveryPage[ToolProfileResponse])
def list_discovery_tools(run_id: RecordId, db: Database, limit: PageLimit = 20, offset: PageOffset = 0):
    with _read_discovery(db):
        if db.scalar(select(DiscoveryRun.id).where(DiscoveryRun.id == run_id)) is None:
            raise HTTPException(status_code=404, detail="Discovery run not found")
        total = db.execute(
            select(func.count()).select_from(DiscoveryRunTool).where(DiscoveryRunTool.run_id == run_id)
        ).scalar_one()
        profiles = db.scalars(
            select(ToolProfile)
            .join(DiscoveryRunTool, ToolProfile.id == DiscoveryRunTool.tool_profile_id)
            .where(DiscoveryRunTool.run_id == run_id)
            .order_by(ToolProfile.name, ToolProfile.id)
            .limit(limit)
            .offset(offset)
        )
        return DiscoveryPage[ToolProfileResponse](
            items=[_tool_response(profile) for profile in profiles],
            total=total,
            limit=limit,
            offset=offset,
        )


@router.get("/assessments/{assessment_id}/discovery-runs", response_model=DiscoveryPage[DiscoveryRunResponse])
def list_assessment_discovery_runs(
    assessment_id: RecordId, db: Database, limit: PageLimit = 20, offset: PageOffset = 0,
):
    with _read_discovery(db):
        if db.scalar(select(Assessment.id).where(Assessment.id == assessment_id)) is None:
            raise HTTPException(status_code=404, detail="Assessment not found")
        association = AssessmentDiscovery.assessment_id == assessment_id
        return _run_page(
            db,
            _run_rows().join(AssessmentDiscovery, AssessmentDiscovery.run_id == DiscoveryRun.id).where(association),
            select(func.count()).select_from(AssessmentDiscovery).where(association),
            limit,
            offset,
        )
