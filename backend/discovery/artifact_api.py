# Artifact-linked MCP discovery: initialize and tools/list only.
from __future__ import annotations

import asyncio
import hashlib
import logging
import platform
import shutil
from threading import Lock
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from database import get_db
from discovery import client, sandbox
from discovery.api import _database_error, _run_response
from discovery.persistence import persist_discovery_run
from discovery.schemas import ArtifactDiscoveryResponse
from models import Artifact, ArtifactContent, DiscoveryScope


router = APIRouter(tags=["discovery"])
Database = Annotated[Session, Depends(get_db)]
RecordId = Annotated[int, Path(gt=0, le=2**63 - 1)]
_artifact_discovery_slot = Lock()
logger = logging.getLogger(__name__)


def _persist_artifact(db, result, artifact_id, digest, environment):
    try:
        run = persist_discovery_run(
            db, result,
            source="artifact_observation",
            source_fingerprint=digest,
            artifact_id=artifact_id,
            execution_environment=environment,
            status=result.get("status") if isinstance(result, dict) else None,
        )
        scope = db.get(DiscoveryScope, run.scope_id)
        created = run.observation_count == 1
        output = ArtifactDiscoveryResponse(
            **_run_response(run, scope).model_dump(), created=created,
        )
        response = JSONResponse(
            status_code=201 if created else 200,
            content=output.model_dump(mode="json"),
        )
        db.commit()
        return response
    except ValueError:
        db.rollback()
        raise HTTPException(502, "Uploaded server returned an invalid discovery result.") from None
    except HTTPException:
        db.rollback()
        raise
    except Exception as error:
        db.rollback()
        raise _database_error(error) from None


@router.post(
    "/discovery/artifacts/{artifact_id}",
    response_model=ArtifactDiscoveryResponse,
    status_code=201,
    responses={200: {"model": ArtifactDiscoveryResponse, "description": "Existing discovery snapshot"}},
)
async def discover_uploaded_artifact(artifact_id: RecordId, db: Database):
    # Launch one registered Python stdio server in the restricted Docker worker.
    if not _artifact_discovery_slot.acquire(blocking=False):
        raise HTTPException(503, "Artifact discovery is busy", headers={"Retry-After": "1"})
    container_name = None
    try:
        artifact = db.get(Artifact, artifact_id)
        if artifact is None:
            raise HTTPException(404, "Artifact not found.")
        content = db.get(ArtifactContent, artifact_id)
        if content is None:
            raise HTTPException(409, "Upload artifact content before starting discovery.")
        if artifact.transport != "stdio":
            raise HTTPException(422, "Uploaded discovery currently supports stdio transport only.")
        try:
            script_name = sandbox.validate_launch_command(artifact.launch_command)
        except sandbox.InvalidLaunchCommand as error:
            raise HTTPException(422, str(error)) from None

        blob = bytes(content.content)
        digest = hashlib.sha256(blob).hexdigest()
        if (
            not blob or len(blob) > sandbox.MAX_ARTIFACT_BYTES
            or content.size_bytes != len(blob) or content.sha256 != digest
        ):
            raise HTTPException(409, "Stored artifact bytes do not match their registered size and SHA-256.")

        # Do not hold a SQLite read transaction while the child process runs.
        db.rollback()
        try:
            image_id = await run_in_threadpool(sandbox.inspect_runtime)
        except sandbox.SandboxUnavailable as error:
            raise HTTPException(503, str(error)) from None

        environment = {
            "transport": "stdio",
            "runtime": "docker",
            "sandbox_profile": "mcpred-docker-no-network-readonly-v1",
            "sandbox_image": sandbox.IMAGE,
            "sandbox_image_id": image_id,
            "mcp_sdk_version": "1.30.0",
            "python_version": "3.11",
            "network": "none",
            "filesystem": "read-only",
            "memory_mb": 256,
            "cpu_limit": "0.50",
            "pids_limit": 64,
            "host_platform": platform.system().lower(),
            "entrypoint": script_name,
        }

        try:
            with sandbox.stage_artifact(blob, script_name) as staged:
                container_name, docker_args = sandbox.container_invocation(staged, script_name, image_id)
                docker_executable = shutil.which("docker") or "docker"
                result = await client.discover_tools(
                    command=docker_executable, args=docker_args,
                    timeout_seconds=30, max_pages=20, max_tools=1000,
                )
        except client.DiscoveryTimeoutError:
            raise HTTPException(504, "Uploaded MCP server did not complete discovery within 30 seconds.") from None
        except client.DiscoveryProtocolError as error:
            logger.exception(
                "Uploaded MCP discovery failed for artifact_id=%s; original cause and child stderr follow.",
                artifact_id,
            )
            logger.error("Uploaded MCP discovery diagnostic: %s", error)
            raise HTTPException(
                502,
                "Uploaded MCP server failed MCP initialization or tools/list. See backend terminal for the underlying diagnostic.",
            ) from None
        except asyncio.CancelledError:
            raise
        except HTTPException:
            raise
        except Exception:
            logger.exception(
                "Unexpected restricted uploaded-server discovery failure for artifact_id=%s",
                artifact_id,
            )
            raise HTTPException(502, "Restricted uploaded-server discovery failed. See backend logs.") from None
        current = db.get(ArtifactContent, artifact_id)
        if (
            current is None or current.sha256 != digest
            or hashlib.sha256(bytes(current.content)).hexdigest() != digest
        ):
            db.rollback()
            raise HTTPException(409, "Artifact content changed during discovery; result was not stored.")
        db.rollback()
        await asyncio.sleep(0)
        return await run_in_threadpool(_persist_artifact, db, result, artifact_id, digest, environment)
    finally:
        if container_name is not None:
            await run_in_threadpool(sandbox.cleanup_container, container_name)
        _artifact_discovery_slot.release()
