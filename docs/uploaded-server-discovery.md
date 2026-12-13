# Uploaded Python MCP server discovery (Modules 1–3)

## Initial supported integration

- One uploaded `.py` file per artifact.
- MCP Python SDK 1.30.0.
- stdio transport.
- Launch metadata exactly `python <script.py>`; registered bytes are staged under that safe script basename in `/artifact/`.
- Discovery performs MCP initialization and paginated `tools/list` only.
- No tool method is invoked.
- Module 3 generation uses the persisted JSON input schema and verifies the registered artifact SHA-256. It never imports or executes uploaded code.

## Build the restricted worker image

Start Docker Desktop with the Linux engine, then run from the repository root:

```powershell
docker info
docker build -t mcpred-discovery-python:1.30.0 -f backend/discovery/sandbox/Dockerfile backend/discovery/sandbox
```

The runtime container uses:
- `--network none`;
- read-only root filesystem and read-only artifact mount;
- non-root UID 65534;
- all Linux capabilities dropped;
- no-new-privileges;
- 256 MiB memory, 0.5 CPU and 64 PID limits;
- a small no-exec temporary filesystem.

This is a restricted local Docker execution boundary for a controlled lab demonstration, not a claim of hardened isolation against every malicious container escape. Do not expose it as a public multi-tenant service or treat arbitrary hostile uploads as safe.

## Register and discover

1. Register an artifact with transport `stdio`.
2. Set launch command to `python mcpred_sample_server.py`.
3. Upload the actual `mcpred_sample_server.py` bytes.
4. Open the artifact page and choose **Discover uploaded server**.
5. The API verifies stored size and SHA-256, stages the exact bytes under the registered launch-script basename, launches the restricted container and performs `initialize` + `tools/list`.
6. Discovery is persisted directly against `artifact_id` and `artifact_sha256`; an assessment is not required.
7. Open the discovery run and inspect actual tool schemas and fingerprints.
8. Open a tool to check seed eligibility and generate offline synthetic examples.

## Module 3 provenance

Artifact-observation profiles are eligible only when discovery is complete, the schema is supported by the existing bounded validator, the stored schema fingerprint matches, and the artifact scope SHA-256 matches the registered content bytes.

The existing eight-candidate limit and zero-probe policy are retained. The engine generates JSON argument candidates only; it does not call MCP tools.

## Current boundaries

- Python single-file stdio servers only; no Node.js, package installation from uploaded requirements, streamable HTTP, or custom runtime arguments.
- Uploaded server startup code executes inside the restricted Docker container. Tool methods are not invoked.
- Docker must be running with the Linux engine and the pinned worker image built.
- Cross-artifact-version R3.4 comparison rules are unchanged by this installer.
