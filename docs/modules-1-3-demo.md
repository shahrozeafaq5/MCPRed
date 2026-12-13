# Demonstrating Modules 1–3

Use the [isolated startup instructions](../README.md). All steps use loopback services. The UI has no runtime security verdicts. Use a plain text file containing a synthetic catalog note.

1. Open Projects. Create a project, edit its description, and register a synthetic artifact. Use version 1, stdio and an inert launch field such as unused. Upload the text file. Capture the SHA-256 and artifact ID.
2. Register version 2 in the same project. Upload a revised file with the first artifact ID as predecessor. Follow the predecessor link and return. Add a configuration using defaults and create an assessment snapshot. Capture the artifact and configuration details. An artifact awaiting sandbox discovery has no observed tools yet.
3. Open Discovery and choose Discover fixture. Only the repository fixture is enumerated. Repeating this on unchanged inputs increments the observation count. Open echo, inspect the declared string parameter, original input schema, limitations and fingerprints. Capture the parameter view.
4. Click Generate seed examples. Record the count and stopping reason and open a candidate to inspect its stored JSON. Repeat from echo and compare the observation IDs and reused candidate IDs. Try add and read_note. No tool calls are made.
5. In Discovery open Synthetic catalog (offline declarations), then list_books and Compare schemas. Select version 1 as earlier and 2 as later. These two static inputs are deliberately supplied by the isolated launcher and have their own fixture identity. They are separate from the uploaded file and live fixture. An unchanged rediscovery cannot manufacture a second version.
6. Compare and capture the directions, versions, engine revision, duration and side-by-side declarations. The count limit rises from 10 to 20. Every former input is accepted by the later declaration. A count of 11 is a witness against reverse inclusion. Open the saved report from comparison history and reload it.
7. For previously stored artifact observations select the project and artifact in Compatibility. Only stored declarations can participate. A different artifact digest or execution environment creates a different discovery scope. The predecessor pointer alone cannot establish that two tools represent the same service.

## Persistent setup

Stop writers, back up backend/mcpred.db and verify the [discovery guards](checkpoint-a-migration.md) and [generation storage](generation-storage-integrity.md). For an existing configured database install comparison history once from the repository root:

```powershell
Set-Location backend
if (!(Test-Path .\mcpred.db)) { throw 'Expected an existing database' }
@'
from database import engine
from compatibility import install_compatibility
with engine.begin() as connection:
    install_compatibility(connection)
'@ | ..\venv\Scripts\python.exe -B -
if ($LASTEXITCODE) { throw 'Check storage prerequisites' }
..\venv\Scripts\python.exe -m uvicorn main:app --host 127.0.0.1 --port 8000
```

Use port 8000 as MCPRED_API_ORIGIN in the frontend terminal. This mode uses actual historical records. Demo declarations are available only via the disposable launcher.

## Architecture and HTTP interface

Vite proxies /api to FastAPI. Discovery snapshots reference immutable profile content through discovery_run_tools. The comparison service validates both associations and chronology, then calls the R3.4 implementation on stored input schemas. The analytical engine runs first. Its bounded fallback requires complete finite supersets and validates candidates under the selected dialect. Unknown is a legitimate outcome. Syntactic differences are review aids, and changes to annotations alone do not establish changed input acceptance.

* GET /compatibility/capabilities describes the revision and supported fragment.
* GET /compatibility/tools lists stored declarations. Filter by artifact_id or by run_id and profile_id for related declarations.
* POST /compatibility/compare accepts only old_run_id, old_profile_id, new_run_id and new_profile_id. Use positive integer IDs. Earlier and later declarations must share server, tool name and scope.
* GET /compatibility/history accepts limit and offset. GET /compatibility/history/{id} opens the stored result.

Old subset new alone indicates expansion. The reverse alone indicates restriction. Both imply equivalence, including identical declarations. Neither implies incomparable domains, which may overlap. Null directions indicate abstention. The result describes JSON input compatibility only. The local application has no public authentication boundary.
