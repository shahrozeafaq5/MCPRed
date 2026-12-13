# MCPRed — Final Modules 1–3 demonstration

This runbook describes the local demonstration after completing the Modules 1–3 integration.

## What is prepared

- Existing project and artifact records are preserved.
- Module 2 controlled-fixture discovery stores declared tool interfaces and profiles.
- Module 3 stores bounded synthetic argument examples for eligible discovered tools.
- Two explicitly synthetic offline `list_books` declarations are stored in one controlled-fixture scope under `Synthetic catalog (offline declarations)`:
  - earlier declaration: `count` is an integer from 1 through 10;
  - later declaration: `count` is an integer from 1 through 20.
- An R3.4 comparison is stored. Expected direction: the later schema expands the accepted input set.
- Compatibility history is available in the React workspace.

The bundled fixture is enumerated through its declared interface. Its tools are not invoked. The additional `list_books` comparison pair is synthetic demonstration data, not a discovery from an uploaded server. Uploaded artifacts are not launched by this workflow.

## Start the application

Terminal 1:

```powershell
cd E:\MCPRed\backend
..\venv\Scripts\python.exe -m uvicorn main:app --host 127.0.0.1 --port 8000
```

Terminal 2:

```powershell
cd E:\MCPRed\frontend
npm.cmd run dev
```

Open the Vite URL printed in Terminal 2 (normally `http://127.0.0.1:5174/`).

## Demonstration order

1. **Projects:** show project and artifact registration, content SHA-256 and predecessor metadata.
2. **Discovery:** show the stored bundled-fixture discovery run and its tool inventory.
3. **Tool inspection:** open `add`, `echo` or `read_note`; explain declared schemas and fingerprints.
4. **Generation:** review stored synthetic arguments, validation diagnostics, resource bindings and provenance. These are generated inputs, not execution results.
5. **Compatibility:** choose “All stored tools, including fixtures”, select `Synthetic catalog (offline declarations) / list_books`, select the earlier and later snapshots, and compare. Expected result: `expanded`.
6. **History:** open the saved comparison to review directional inclusion, schema hashes, engine revision, evidence and declaration differences.

## Research and provenance limits

- R3.4 compares declared JSON Schema input acceptance, not actual runtime behaviour.
- Comparison is restricted to the same discovery scope, server identity and tool name. Unrelated artifact scopes are not merged without a separately validated artifact-lineage design.
- The synthetic `list_books` snapshots are controlled demonstration data, not a public MCP server or an uploaded artifact.
- Module 3 generates and stores bounded synthetic arguments. It does not execute tools, discover vulnerabilities or produce runtime security findings.
- Modules 1–3 do not yet provide sandbox execution, runtime effect tracing or adaptive effect-guided exploration.
