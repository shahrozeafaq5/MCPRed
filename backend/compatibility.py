"""Offline comparison of persisted MCP declarations. No application startup DDL."""
import hashlib
import json
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path as FilePath
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Response
from jsonschema import Draft6Validator, Draft7Validator, Draft201909Validator, Draft202012Validator
from jsonschema.exceptions import SchemaError
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import (JSON, CheckConstraint, Column, ForeignKeyConstraint, Integer, LargeBinary,
                        MetaData, Table, cast, func, inspect, select)
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from database import get_db, require_configured_sqlite
from discovery import _schema_drift_r3_core as core
from discovery import schema_drift as r1, schema_drift_r31 as r31
from discovery import schema_drift_r33 as r33, schema_drift_r34 as r34
from models import (DiscoveryIntegrityError, DiscoveryRun, DiscoveryRunTool, DiscoveryScope,
                    ToolProfile, require_discovery_integrity)

router = APIRouter(prefix="/compatibility", tags=["compatibility"])
Database = Annotated[Session, Depends(get_db)]
Limit = Annotated[int, Query(ge=1, le=100)]
Offset = Annotated[int, Query(ge=0, le=10000)]
Selector = Annotated[int | None, Query(gt=0, le=2**63-1)]
Identifier = Annotated[int, Field(strict=True, gt=0, le=2**63-1)]
VALIDATORS = {"draft6": Draft6Validator, "draft7": Draft7Validator,
              "2019-09": Draft201909Validator, "2020-12": Draft202012Validator,
              "assumed-2020-12": Draft202012Validator}
REVISION = hashlib.sha256(b"".join(FilePath(m.__file__).read_bytes()
                                   for m in (r1, r31, core, r33, r34))).hexdigest()
ENGINE = "R3.4"


class ComparisonRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    old_run_id: Identifier
    old_profile_id: Identifier
    new_run_id: Identifier
    new_profile_id: Identifier


class Summary(ComparisonRequest):
    id: int
    created_at: str
    name: str
    server_name: str
    scope_id: int
    old_version: str
    new_version: str
    engine: str
    revision: str
    method: str
    classification: Literal["equivalent", "expanded", "restricted", "incomparable", "unknown"]
    old_subset_new: bool | None
    new_subset_old: bool | None
    old_hash: str
    new_hash: str
    old_dialect: str
    new_dialect: str
    duration_ms: float
    evidence: dict
    reason: str | None
    unsupported_constraints: list[str]


class Detail(Summary):
    old_schema: dict | bool
    new_schema: dict | bool


class Declaration(BaseModel):
    run_id: int
    profile_id: int
    name: str
    server_name: str
    version: str
    observed_at: str
    scope_id: int
    schema_hash: str
    status: str
    source: str
    artifact_id: int | None


class Page(BaseModel):
    total: int
    limit: int
    offset: int


class Tools(Page):
    items: list[Declaration]


class History(Page):
    items: list[Summary]


class Capabilities(BaseModel):
    engine: str
    revision: str
    dialects: list[str]
    methods: list[str]
    limits: dict[str, int]
    limitations: list[str]


# The profile links are the authoritative schema bytes. History keeps results and
# fingerprints so that a changed declaration cannot silently replace evidence.
history = Table(
    "schema_comparisons", MetaData(),
    Column("id", Integer, primary_key=True),
    Column("old_run_id", Integer, nullable=False),
    Column("old_profile_id", Integer, nullable=False),
    Column("new_run_id", Integer, nullable=False),
    Column("new_profile_id", Integer, nullable=False),
    Column("report", JSON, nullable=False),
    CheckConstraint("old_run_id != new_run_id"),
    CheckConstraint("json_valid(report)"),
    *(ForeignKeyConstraint([side+"_run_id", side+"_profile_id"],
                           [DiscoveryRunTool.run_id, DiscoveryRunTool.tool_profile_id],
                           ondelete="RESTRICT") for side in ("old", "new")),
)


def install_compatibility(connection):
    """Explicit additive installation in the caller's configured transaction."""
    require_discovery_integrity(connection)
    history.create(connection, checkfirst=True)


@contextmanager
def _transaction(db, *, write=False, storage=True):
    require_configured_sqlite(db.get_bind())
    try:
        if write and not db.in_transaction():
            db.connection(execution_options={"sqlite_begin_mode": "IMMEDIATE"})
        connection = db.connection()
        require_discovery_integrity(connection)
        if storage and not inspect(connection).has_table(history.name):
            raise HTTPException(503, "Comparison history installation required. See the demonstration guide.")
        yield
        if write:
            db.commit()
    except DiscoveryIntegrityError:
        db.rollback()
        raise HTTPException(503, "Discovery migration required. See docs/checkpoint-a-migration.md.") from None
    except SQLAlchemyError:
        db.rollback()
        raise HTTPException(503, "Comparison storage unavailable. Check installation or retry.") from None
    except Exception:
        db.rollback()
        raise


def _declarations():
    return (select(DiscoveryRun.id.label("run_id"), ToolProfile.id.label("profile_id"),
                   ToolProfile.name, DiscoveryRun.server_name, DiscoveryRun.server_version.label("version"),
                   DiscoveryRun.first_seen_at.label("observed_at"), DiscoveryRun.scope_id,
                   ToolProfile.schema_hash, DiscoveryRun.status, DiscoveryScope.source,
                   DiscoveryScope.artifact_id)
            .select_from(DiscoveryRunTool)
            .join(DiscoveryRun, DiscoveryRunTool.run_id == DiscoveryRun.id)
            .join(DiscoveryScope, DiscoveryScope.id == DiscoveryRun.scope_id)
            .join(ToolProfile, ToolProfile.id == DiscoveryRunTool.tool_profile_id)
            .where(DiscoveryRunTool.scope_id == DiscoveryRun.scope_id,
                   ToolProfile.scope_id == DiscoveryRun.scope_id, ToolProfile.name == DiscoveryRunTool.name))


def _lookup(db, run_id, profile_id):
    row = db.execute(_declarations().where(DiscoveryRun.id == run_id,
                                           ToolProfile.id == profile_id)).mappings().one_or_none()
    if row is None:
        raise HTTPException(404, "Tool profile is absent from this discovery snapshot")
    return Declaration.model_validate(row)


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate key")
    return obj


def _schema(db, declaration):
    # Bound the SQL result before Python decoding. SQLite's escaped JSON can
    # exceed the comparison byte budget even for a small canonical document.
    blob = cast(ToolProfile.input_schema, LargeBinary)
    raw = db.scalar(select(blob).where(ToolProfile.id == declaration.profile_id,
                                       func.length(blob) <= 6 * r1.MAX_BYTES))
    if raw is None:
        raise HTTPException(413, "Stored schema exceeds the comparison input limit")
    try:
        value = json.loads(raw, object_pairs_hook=_unique)
        canonical = r1._check_json(value)
        if type(value) not in (dict, bool):
            raise ValueError("invalid root")
        validator = VALIDATORS.get(r31.dialect(value))
        if validator:
            validator.check_schema(value)
    except r1.Unsupported as exc:
        raise HTTPException(413 if "budget" in str(exc) else 422, str(exc)) from None
    except (ValueError, TypeError, OverflowError, RecursionError, SchemaError):
        raise HTTPException(422, "Malformed stored JSON Schema") from None
    if hashlib.sha256(canonical).hexdigest() != declaration.schema_hash:
        raise HTTPException(409, "Stored schema fingerprint mismatch")
    return value


def _pair(db, request):
    old = _lookup(db, request.old_run_id, request.old_profile_id)
    new = _lookup(db, request.new_run_id, request.new_profile_id)
    if (old.scope_id, old.server_name, old.name) != (new.scope_id, new.server_name, new.name):
        raise HTTPException(422, "Choose the same server, provenance scope and tool name")
    if (old.observed_at, old.run_id) >= (new.observed_at, new.run_id):
        raise HTTPException(422, "Choose distinct snapshots in first-observed order")
    return old, new, _schema(db, old), _schema(db, new)


def compare_stored(db, request):
    """Compare and record within an existing caller-owned transaction."""
    old, new, a, b = _pair(db, request)
    start = time.perf_counter_ns()
    outcome = r34.compare_schemas(a, b)
    elapsed = (time.perf_counter_ns() - start) / 1_000_000
    label = outcome["classification"]
    evidence = dict(outcome.get("evidence", {}))
    evidence.update({k: outcome[k] for k in ("old_unsatisfiable", "new_unsatisfiable",
                                               "analytic_abstention") if k in outcome})
    evidence.update(engine_classification=label, old_discovery=old.status, new_discovery=new.status)
    reason = outcome.get("reason")
    constraints = list(dict.fromkeys(filter(None, (reason, outcome.get("analytic_abstention")))))
    report = dict(created_at=datetime.now(timezone.utc).isoformat(), name=old.name,
                  server_name=old.server_name, scope_id=old.scope_id, old_version=old.version,
                  new_version=new.version, engine=ENGINE, revision=REVISION, method=outcome["method"],
                  classification="equivalent" if label == "identical" else label,
                  old_subset_new=outcome["old_subset_new"], new_subset_old=outcome["new_subset_old"],
                  old_hash=old.schema_hash, new_hash=new.schema_hash, old_dialect=r31.dialect(a),
                  new_dialect=r31.dialect(b), duration_ms=elapsed, evidence=evidence,
                  reason=reason, unsupported_constraints=constraints if label == "unknown" else [])
    ids = request.model_dump()
    key = db.execute(history.insert().values(**ids, report=report)).inserted_primary_key[0]
    return Detail(id=key, **ids, **report, old_schema=a, new_schema=b)


@router.get("/capabilities")
def capabilities() -> Capabilities:
    return Capabilities(engine=ENGINE, revision=REVISION, dialects=list(r31.DIALECTS.values()),
                        methods=["analytic-r3.4", "exact-finite-r3.4"],
                        limits={"schema_bytes": r1.MAX_BYTES, "nodes": r1.MAX_NODES,
                                "depth": r1.MAX_DEPTH, "finite_candidates": r34.MAX_CANDIDATES},
                        limitations=["Missing dialect assumes Draft 2020-12.",
                                     "References, patterns and formats may require abstention.",
                                     "Only declared input acceptance is compared."])


@router.get("/tools")
def tools(db: Database, artifact_id: Selector = None, run_id: Selector = None,
          profile_id: Selector = None, limit: Limit = 20, offset: Offset = 0) -> Tools:
    with _transaction(db, storage=False):
        query = _declarations()
        if artifact_id is not None:
            query = query.where(DiscoveryScope.artifact_id == artifact_id)
        if (run_id is None) != (profile_id is None):
            raise HTTPException(422, "Specify both run_id and profile_id")
        if run_id is not None:
            tool = _lookup(db, run_id, profile_id)
            query = query.where(DiscoveryRun.scope_id == tool.scope_id,
                                DiscoveryRun.server_name == tool.server_name, ToolProfile.name == tool.name)
        total = db.scalar(select(func.count()).select_from(query.subquery()))
        rows = db.execute(query.order_by(DiscoveryRun.first_seen_at.desc(), DiscoveryRun.id.desc(),
                                         ToolProfile.id).limit(limit).offset(offset)).mappings()
        return Tools(items=list(rows), total=total, limit=limit, offset=offset)


@router.post("/compare", status_code=201)
def compare(request: ComparisonRequest, db: Database, response: Response) -> Detail:
    response.headers["Cache-Control"] = "no-store"
    with _transaction(db, write=True):
        return compare_stored(db, request)


def _summary(row):
    return Summary(**{k: v for k, v in row.items() if k != "report"}, **row["report"])


@router.get("/history")
def list_history(db: Database, limit: Limit = 20, offset: Offset = 0) -> History:
    with _transaction(db):
        total = db.scalar(select(func.count()).select_from(history))
        entries = db.execute(select(history).order_by(history.c.id.desc()).limit(limit).offset(offset))
        return History(items=[_summary(row) for row in entries.mappings()], total=total,
                       limit=limit, offset=offset)


@router.get("/history/{comparison_id}")
def detail(comparison_id: Annotated[int, Path(gt=0, le=2**63-1)], db: Database) -> Detail:
    with _transaction(db):
        row = db.execute(select(history).where(history.c.id == comparison_id)).mappings().one_or_none()
        if row is None:
            raise HTTPException(404, "Comparison not found")
        summary = _summary(row)
        old, new, a, b = _pair(db, summary)
        if (old.schema_hash, new.schema_hash, old.scope_id, old.name, old.server_name) != (
                summary.old_hash, summary.new_hash, summary.scope_id, summary.name, summary.server_name):
            raise HTTPException(409, "Comparison provenance changed")
        return Detail(**summary.model_dump(), old_schema=a, new_schema=b)
