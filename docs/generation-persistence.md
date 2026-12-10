# Offline example persistence (3B)

The persistence API accepts observations of synthetic seed examples from the installed offline generator. It uses a separate SQLAlchemy metadata collection. Importing the API, starting the application and running discovery do not install the new tables.

## Explicit installation

Back up the chosen SQLite database. On an explicitly selected database that already has Module 2 tables and Checkpoint A integrity guards, use the following from Python with backend on the import path. Installation is additive, transactional, and refuses a partial or existing set of generation tables. No data backfill or fingerprint migration is required.

```python
from sqlalchemy import create_engine
from database import configure_sqlite_engine
from generation.storage_models import install_generation_storage

target = configure_sqlite_engine(create_engine(selected_sqlite_url))
with target.begin() as connection:
    install_generation_storage(connection)
```

## Writing and reading observations

Obtain the tool context using generation.persistence.generation_context(session, discovery_run_id, profile_id). This binds the v1 ToolContext to the persisted discovery scope key (including execution environment), stored profile hash, original schema hash, source and discovery coverage. Supply this context to generate with the intended Limits and Manifest. Earlier results made with a different context identity must be generated again for the stored profile.

Call persist_generation(session, discovery_run_id, profile_id, result, manifest=manifest, limits=limits, synthetic_only=True) and commit or roll back the outer transaction. Use only synthetic schemas, literals and manifest resources cleared for storage. The declaration is a data-origin requirement; the service cannot infer whether an arbitrary literal is a secret. Raw manifests and artifact contents are never copied into the generation tables.

Each successful call inserts one generation_runs observation. Its bounded JSON report contains the original generation configuration and digest, generator/runtime version, plan identity, status, counters and limitations. Its event JSON records the generator's existing diagnostics. The timestamp records persistence time. generated_candidates stores the original canonical UTF-8 argument bytes once per profile, manifest digest and candidate hash. generation_examples joins the two with position and resource bindings. To reload, order the links by position, join candidate_id to generated_candidates.id and decode the bytes with json.loads. The report and events are independently readable for zero-candidate outcomes.

Composite foreign keys require run membership in the actual discovery snapshot and require candidate and observation profile/manifest agreement. SQLite blocks updates to observations, links, candidate content and profiles referenced by generation history. Database administrators and writers that can change the schema are outside the integrity boundary.

## Verification and transaction limits

The service prechecks concrete contract types, counts and byte lengths, then compares the supplied result with deterministic offline regeneration from authoritative discovery data. This verifies schema validation, identity, diagnostics and membership together, including observations with zero examples. The persisted batch comes from this verified reproduction. Reproduction requires the same generator version, runtime and dependency versions. This interface supports seed observations with zero probe quota and depth zero. It does not import mutation results or arbitrary hand-authored examples.

The service caps report bytes at 16 KiB, stored schema input at 2 MiB before decoding, and applies the existing candidate, manifest, binding and configured pool limits before comparing untrusted result data. The SQL schema enforces absolute payload ceilings separately. Replay consumes additional CPU and can hold the SQLite write reservation during bounded generation. Logical limits are not process memory or CPU isolation.

An idle configured session acquires BEGIN IMMEDIATE before lookup. A caller with an existing transaction keeps that transaction's lock mode. Flush pending ORM edits first. Each batch uses a savepoint and never commits the caller's transaction. A lock timeout or a read-to-write upgrade conflict requires retrying the entire outer transaction. Successful retries after an already committed call intentionally create another observation; this API has no observation idempotency key.
