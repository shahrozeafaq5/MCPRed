# MCPRed | Modules 1–3

A local React workspace and FastAPI service for artifact registration, assessment snapshots, controlled MCP interface discovery, offline JSON examples and R3.4 comparison of declared inputs.

## Isolated demonstration

From the repository root in PowerShell, use Python 3.11 with Node 22 and npm. For a fresh environment run:

```powershell
py -3.11 -m venv venv
.\venv\Scripts\python.exe -m pip install -r backend/requirements.txt -r backend/generation/requirements.txt
```

Start the disposable API in terminal 1:

```powershell
.\venv\Scripts\python.exe -B backend/demo.py
```

Start Vite in terminal 2:

```powershell
Set-Location frontend
npm.cmd ci
$env:MCPRED_API_ORIGIN = 'http://127.0.0.1:8081'
npm.cmd run dev
```

Open http://127.0.0.1:5174/ and http://127.0.0.1:8081/docs. The demo database lasts for this backend process. Stop with Ctrl+C. To retain history follow the [persistent setup and demonstration guide](docs/modules-1-3-demo.md).

## Verification

```powershell
.\venv\Scripts\python.exe -B -m unittest discover -s tests
Set-Location frontend
npm.cmd test
npm.cmd run build
```

See the [R3 audit](research/schema_drift/R3-AUDIT.md) for development-only benchmark results and [engine contract](docs/schema-drift-r3.md) for the supported fragment. Historical benchmark coverage is separate from live comparisons.
