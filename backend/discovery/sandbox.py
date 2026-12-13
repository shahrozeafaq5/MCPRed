# Restricted Docker launcher for uploaded single-file Python MCP servers.
from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import uuid
from contextlib import contextmanager
from pathlib import Path

IMAGE = "mcpred-discovery-python:1.30.0"
MAX_ARTIFACT_BYTES = 10 * 1024 * 1024


class SandboxUnavailable(RuntimeError):
    pass


class InvalidLaunchCommand(ValueError):
    pass


def validate_launch_command(command: str) -> str:
    # Validate metadata without executing or shell-interpreting it.
    if not isinstance(command, str) or len(command) > 1024:
        raise InvalidLaunchCommand("A Python launch command is required.")
    parts = command.strip().split()
    if len(parts) != 2:
        raise InvalidLaunchCommand(
            "Uploaded discovery currently supports exactly: python <server.py>."
        )
    executable = parts[0].replace("\\", "/").rsplit("/", 1)[-1].lower()
    if executable not in {"python", "python.exe", "python3", "python3.exe", "python3.11"}:
        raise InvalidLaunchCommand("Only a Python 3 single-file MCP server is supported.")
    script = parts[1]
    if (
        "/" in script or "\\" in script
        or not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}\.py", script, re.IGNORECASE)
    ):
        raise InvalidLaunchCommand("The launch command must name one local .py file without arguments.")
    return script


def inspect_runtime() -> str:
    # Return the local immutable worker-image ID, or an actionable error.
    if shutil.which("docker") is None:
        raise SandboxUnavailable("Docker CLI is not installed. Install and start Docker Desktop.")
    try:
        info = subprocess.run(
            ["docker", "info", "--format", "{{.OSType}}"],
            capture_output=True, text=True, timeout=8, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        raise SandboxUnavailable("Docker Linux engine is unavailable. Start Docker Desktop and retry.") from None
    if info.returncode != 0 or info.stdout.strip().lower() != "linux":
        raise SandboxUnavailable("Docker Linux engine is unavailable. Start Docker Desktop and retry.")
    try:
        image = subprocess.run(
            ["docker", "image", "inspect", "--format", "{{.Id}}", IMAGE],
            capture_output=True, text=True, timeout=8, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        raise SandboxUnavailable("Could not inspect the MCPRed discovery image.") from None
    image_id = image.stdout.strip()
    if image.returncode != 0 or not image_id.startswith("sha256:"):
        raise SandboxUnavailable(
            "MCPRed discovery image is not built. Run: "
            "docker build -t mcpred-discovery-python:1.30.0 "
            "-f backend/discovery/sandbox/Dockerfile backend/discovery/sandbox"
        )
    return image_id


@contextmanager
def stage_artifact(content: bytes, filename: str = "server.py"):
    # Stage exact registered bytes for a read-only bind mount.
    if type(content) is not bytes or not content or len(content) > MAX_ARTIFACT_BYTES:
        raise ValueError("Artifact content must be nonempty and no larger than 10 MiB.")
    if not isinstance(filename, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}\.py", filename, re.IGNORECASE):
        raise ValueError("Invalid staged Python filename.")
    with tempfile.TemporaryDirectory(prefix="mcpred-discovery-") as temporary:
        directory = Path(temporary).resolve()
        script = directory / filename
        script.write_bytes(content)
        try:
            os.chmod(directory, 0o755)
            os.chmod(script, 0o444)
        except OSError:
            pass
        yield directory


def container_invocation(directory: Path, filename: str = "server.py", image_id: str | None = None) -> tuple[str, list[str]]:
    # Run the immutable image ID inspected during preflight, not a mutable tag.
    if not isinstance(filename, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}\.py", filename, re.IGNORECASE):
        raise ValueError("Invalid staged Python filename.")
    image_ref = image_id or IMAGE
    if image_id is not None and not re.fullmatch(r"sha256:[a-f0-9]{64}", image_id):
        raise ValueError("Invalid Docker image identity.")
    name = "mcpred-discovery-" + uuid.uuid4().hex[:20]
    source_path = str(Path(directory).resolve())
    if os.name == 'nt':
        source_path = source_path.replace("\\", "/")
        if source_path.startswith("//?/"):
            source_path = source_path[4:]
    mount = f"type=bind,source={source_path},target=/artifact,readonly"
    args = [
        "run", "--rm", "--init", "--interactive", "--name", name,
        "--network", "none",
        "--read-only",
        "--tmpfs", "/tmp:rw,noexec,nosuid,nodev,size=16m",
        "--memory", "256m", "--memory-swap", "256m",
        "--cpus", "0.50", "--pids-limit", "64",
        "--cap-drop", "ALL",
        "--security-opt", "no-new-privileges:true",
        "--user", "65534:65534",
        "--ulimit", "nofile=64:64",
        "--mount", mount,
        "--env", "PYTHONDONTWRITEBYTECODE=1",
        "--env", "PYTHONUNBUFFERED=1",
        image_ref, f"/artifact/{filename}",
    ]
    return name, args


def cleanup_container(name: str | None) -> None:
    if not name or shutil.which("docker") is None:
        return
    try:
        subprocess.run(
            ["docker", "rm", "--force", name],
            capture_output=True, text=True, timeout=6, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        pass
