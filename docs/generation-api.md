# Checkpoint 3C — Read-only generation inspection

This checkpoint exposes stored, previously verified **synthetic offline examples**. It does not run the generation engine, invoke an MCP tool, call a remote service, create database records, install tables or perform any migration. It is a local development/admin interface, not an authenticated multi-tenant service. Do not expose it publicly or store secrets in the underlying data.

## Routes

All IDs are positive signed 64-bit integers. Run lists use descending run ID order, default limit 20, maximum 100. Example lists use ascending position, default and maximum limit 16. Offsets range from 0 to 10,000. Lists return `items`, `total`, `limit`, `offset`. A run summary contains its ID, discovery run ID, profile ID, manifest digest and persistence timestamp. It deliberately omits the potentially large report and events. Successful reads carry `Cache-Control: no-store`.

| Method | Path | Contents |
|---|---|---|
| GET | `/generation/runs` | All run summaries |
| GET | `/generation/runs/{run_id}` | Run summary, decoded report and events |
| GET | `/generation/runs/{run_id}/examples` | Positions, decoded resource bindings, unique candidate identities and decoded JSON arguments |
| GET | `/generation/candidates/{candidate_id}` | One unique stored candidate |
| GET | `/discovery/runs/{run_id}/generation-runs` | Summaries belonging to the selected discovery snapshot |

Unknown IDs return 404 (including a nonexistent discovery run); an existing discovery run with no generation history returns an empty page. Invalid path or pagination parameters return 422. Missing storage tables or named installation guards return a sanitized 503. SQLite busy/locked errors return 503 with `Retry-After: 1`. Other database or malformed persisted JSON failures return a sanitized 500. No internal SQL/error message is returned for those failures.

## Storage and limits

Generation metadata remains separate from `database.Base`. Mounting the router does not change the startup `create_all` call. A configured SQLite read transaction begins before storage checks and is shared by the count and page reads; the existing `get_db` dependency closes the session. Example joins include the stored profile and manifest identity. The endpoint does not recalculate candidate fingerprints, replay generation, or certify historical data.

Run detail selects at most 16 KiB of report and 2 MiB of events; candidate arguments and individual bindings each have a 64 KiB encoded storage ceiling. Example pages select at most 16 pairs of those payloads. SQL checks lengths and BLOB type before transferring large columns to Python. Decoding rejects invalid UTF-8, nonfinite numbers, duplicate object keys, lone Unicode surrogates, excessive depth and incorrect root shapes. These are serialized input ceilings, not upper bounds on response memory, Python object overhead, CPU, or concurrency. A separate process/worker boundary is required for production resource isolation.

The storage check verifies the required named tables and triggers and calls the existing discovery integrity guard. It is not a schema-equivalence check, a full foreign-key audit, or a defense against database administrators. The existing generation schema is not altered. In particular, an UPDATE-only immutability trigger does not necessarily reject `INSERT OR REPLACE`; run/link immutability should receive separate regression coverage and an explicit guard migration if needed. The API does not accept writes.

## Local verification

From the repository root, using its virtual environment:

```powershell
$before = (Get-FileHash backend/mcpred.db).Hash
python -B -m unittest discover -s tests -p 'test_generation_api.py' -v
python -B -m unittest discover -s tests -q
$after = (Get-FileHash backend/mcpred.db).Hash
Write-Host "Database unchanged: $($before -eq $after)"
git diff --check HEAD
```

The new tests use real generation persistence on a disposable SQLite file, not the selected development database. They verify paging, decoded detail, shared candidate content, discovery filtering, missing/invalid inputs, absent installation and trigger, sanitized errors, malformed JSON, a WAL commit between count and page queries, and GET read-only behavior. The previous 153-test baseline plus ten new test methods gives an expected total of 163. Check actual results rather than assuming the count.

Do not install generation storage on `backend/mcpred.db` to make the tests pass. For manual Swagger testing later, explicitly select a disposable or backed-up database with Module 2 integrity guards, following `docs/generation-persistence.md`. Until installed, generation routes intentionally return 503 while existing endpoints remain available.
