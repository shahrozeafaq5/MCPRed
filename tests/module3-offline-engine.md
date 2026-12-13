# MCPRed — Module 3 offline input exploration engine v1

## Status and integration boundary

This is an independently tested, additive implementation package for the offline portion of Module 3 (handoff checkpoints 3A–3E plus a discovery adapter and fixture integration test for 3F). It does not replace any existing project file or touch Module 1/2, SQLite, or the sandbox. A full repository regression and real-fixture integration run on the target Windows environment are still required. The archive's own tests were run on Python 3.13.5 with jsonschema 4.26.0 and referencing 0.37.0; the installed environment on the user's PC is not verified here.

Scope source: MCPRed FYP Scope v2.0, Sections 7.3 (generation/mutation), 7.5 (effect-guided exploration), and 10 (contribution), and the Module 3 Engineering and Research Handoff. The design choices below are MVP proposals, not empirical results or claims of novelty by themselves.

## Architecture

```
verified discovery profile + scope fingerprint + resource manifest + limits
  -> ToolContext / immutable canonical JSON
  -> SchemaValidator: preflight, explicit support status, offline original-schema validator
  -> Planner: bounded ordinary proposals, boundary variants and optional combinations
  -> Pool: whole-argument validation, deduplication, accounting, immutable candidates
  -> mutate(context, selected parent, manifest, limits)
  -> bounded type-aware edits + whole-argument validation + derivation records
  -> later scheduler / sandbox integration (not implemented here)
```

| File | Responsibility |
|---|---|
| `canonical.py` | Strict JSON types, finite numbers, structural and byte bounds, stable SHA-256 identity |
| `contracts.py` | Immutable schema and resource manifest, configuration caps, candidate identity |
| `validation.py` | Explicit Draft 2020-12 subset, offline references, full original-schema checks |
| `seeds.py` | Bounded recursive proposal construction, seeded deterministic alternatives, exact rational numeric boundaries |
| `engine.py` | Candidate pool, full validation, one-edit mutation, controlled marker quota, lineage and accounting |
| `demo.py` | Synthetic examples or actual fixed fixture enumeration, no tool invocation |
| `requirements.txt` | Explicit tested direct dependencies and optional format checker packages |
| `tests/test_generation_core.py` | Core functional, integrity, boundary, budget, oracle, reproducibility tests |
| `tests/test_generation_fixture.py` | Integration test for existing repository-controlled MCP tools/list, no tools/call |

## Supported schema semantics

Default dialect is explicitly Draft 2020-12; same explicit URI accepted, other drafts unsupported. Accept boolean schemas (arguments still must be objects). Supported keywords: type/union, enum, const, numeric min/max/exclusive/multipleOf, string length, object properties/required/additionalProperties/minProperties/maxProperties, homogeneous items/minItems/maxItems/uniqueItems. Common annotation keywords are accepted as inert data; defaults/examples are proposed only if valid. Direct root `$defs` JSON Pointer references are supported with `~0`/`~1` escapes, bounded expansion, no URI percent escaping, no recursive references and no constraint siblings. Original schema is kept unchanged. Full validation is by `jsonschema` against the original schema with an explicitly offline `referencing.Registry`, not by trusting the extractor or merely checking types. `multipleOf` is checked using exact fractions of the serialized decimal numbers; no silent type coercion.

Supported formats: date, date-time, UUID, IPv4, IPv6, URI, URI-reference, provided the corresponding checker is installed. Missing checker -> unsupported, not ignored. Complex regexes (`pattern`, `patternProperties`), allOf/anyOf/oneOf, if/then/else, contains, tuple/prefixItems, dependencies, unevaluated keywords, unknown vocabularies, anchors and dynamic/external refs are deliberately unsupported in v1. A Pydantic-generated schema using `anyOf` will not be falsely accepted; support can be extended after isolated validation budgets and new regressions. No automatic schema reinterpretation. Empty enum admits no instances under the selected validator. The generator is not a satisfiability solver.

## Generation and mutation

- Ordinary seed: first accepted object, favoring const, compatible manifest values, valid default/example/enum alternatives and simple typed values. Optional fields omitted unless needed for a minimum property count. Numeric ordinary choices favor zero or the closest feasible lattice point. Resource-name heuristics are advisory, not security classification.
- Numeric boundaries: inclusive/exclusive and multipleOf use rational arithmetic to choose feasible lattice points. Numbers are bounded to the interoperable 53-bit safe-magnitude envelope; binary float proposals are revalidated. The engine may omit a mathematically feasible decimal if its Python/JSON representation cannot be validated exactly.
- String lengths, enum choices, booleans, arrays, nested objects, permitted extra properties and optional fields generate bounded alternatives; up to a small pair of optional fields is explored, not exhaustive pairwise coverage.
- `mutate()` accepts a selected immutable candidate, rechecks context and manifest identity, validates the parent and applies field/array/boolean/numeric/string/optional-field and schema-alternative changes. Each accepted mutation is validated against the whole original schema. It never modifies the parent. Paths are token lists with integer array indices, not ambiguous dotted strings. Root-level replacement is not a mutation operator in this first version. Local one-edit traversal may stop before every parameter is explored.
- Controlled marker descriptors: four inert strings (path, shell, request, template categories), fixture-only, opt-in quota default zero. These are not actual adversarial exploit payloads or proof of vulnerability coverage. Coordinate any executable lab probe fixtures and allowlisted resources with the sandbox owner before expanding this interface.
- `resource_bindings` labels a name/format hint as `manifest_match` or `resource_unbound`. Matching a manifest value does not prove existence, reachability, containment or runtime acceptance. Unbound values are synthetic/declared candidates and must not be dispatched blindly. The manifest is supplied by a trusted caller; it is data, not a resource authorization mechanism. The sandbox enforces actual containment and network restrictions. A heuristic may miss a resource parameter or misidentify a normal field.

## Identity, provenance and reproducibility

Schema hash uses sorted-key compact UTF-8 JSON (same convention as existing Module 2 profiler); adapter recomputes it and rejects mismatch. Candidate hash includes identity version, context identity (source, scope fingerprint, tool, schema and optional profile fingerprint), manifest fingerprint and argument digest. It excludes observation time, config, mutation operator and parent identity. `1` vs `1.0` have distinct serialized content identity; JSON Schema equality may treat them as equal. Array order is preserved. A→B→A reuses A's hash; parent and depth live on each derivation/candidate instance, not in payload identity. The result preserves valid duplicate derivation events within its byte budget. It does not maintain a global cross-plan corpus, database IDs, assessment links, or a persistent derivation DAG; the later scheduler/persistence layer must associate plan instances and monotonic derivation records without interpreting payload-hash cycles as a lineage cycle.

The plan hash includes generator version, configuration, Python/jsonschema/referencing/format dependency versions, available formats, context, manifest and parent/depth. A locally seeded PRNG orders alternatives, no global randomness. Exact replay requires compatible runtime/dependency versions and manifest. Context is caller-supplied; `from_profile` verifies schema hash but cannot verify a database association without the trusted storage adapter. Do not pass arbitrary HTTP-supplied profile or scope hashes as trusted artifact observations. The included demo/fixture test uses explicitly demo-only scope/manifest values, not stored assessment associations.

## Resource ceilings and outcomes

Default: 32 unique candidates, 256 final proposals, 16 candidate depth, 256 JSON nodes (including keys), 1024 chars/string, 32 array items, 64 object properties, 16 KiB canonical arguments, 512 KiB retained candidates/events accounting, depth 3 for mutation. All have hard upper caps. The schema input envelope is 256 KiB, 4096 JSON nodes, 24 depth, 4096 chars/text; reference expansion visits capped at 4096 and reference depth at 16. Proposal planning uses up to 4096 charged work steps and 4 MiB of serialized local alternatives, plus a cap of 8/16/24 alternatives per schema node according to profile. These are accounting bounds, not measured process memory limits or wall-clock deadlines. Retained candidate/event bytes exclude the small result envelope and Python object overhead; JSON pretty printing can increase bytes. Metadata binding budget is separately bounded. Resource-bound attempts are rejected or reported as indeterminate. No arbitrary regex or remote ref retrieval. CPU-intensive untrusted schemas require process isolation with real memory/time limits before API exposure. Do not mistake a thread timeout or this static cap for a hard process memory/CPU sandbox.

`attempts = accepted + duplicates + invalid + indeterminate + skipped` counts final pool proposals; internal planner proposals have separate internal work accounting and are not runtime invocations. `ordinary_seed_found` applies to initial generation, not mutation. `proposal_exhausted` means only the finite local plan was exhausted. A `complete` result means that finite plan finished without a known limit/partial discovery, never that the schema input space is exhausted. `no_valid_candidate_within_budget` is not a proof of unsatisfiability. Partial discovery is independent of schema support, and no result claims runtime security or absence of hidden effects.

## How to use the pure engine

From repository backend directory:

```python
from generation import ToolContext, Manifest, Limits, generate, mutate

context = ToolContext(
    source_kind="controlled_fixture", scope_fingerprint="a" * 64,
    tool_name="read_note", schema={"type": "object", "properties": {
        "note_id": {"type": "integer", "minimum": 1, "maximum": 3}},
        "required": ["note_id"], "additionalProperties": False})
manifest = Manifest(environment_id="local-demo", resources=[
    {"id": "note-one", "kind": "identifier", "value": 1}])
result = generate(context, manifest, Limits(rng_seed=42, max_candidates=8))
print(result.to_dict())
children = mutate(context, result.candidates[0], manifest)
print(children.to_dict())
```

The real research contribution will consume this interface: choose a parent because it revealed a previously unseen normalized effect, confirm that effect under a compatible fresh worker, then request further mutations and allocate budget. No novelty signal is fabricated or computed from schema-only changes here. Benchmark this same generator/operators with both unguided and effect-guided scheduling under equal execution budgets; confirm effects and count confirmation invocations as part of the budget. Use frozen holdout fixtures and measure discovery recall, effects per 100 calls, and time-to-discovery. Do not tune on held-out triggers.

## Installation, verification and Git

Extract the archive outside the repository, then use `install_module3.py --target E:\MCPRed` for dry run and `--apply` after reviewing paths. It only copies the explicit additive files, never overwrites a different existing file or modifies SQLite/Git. Confirm `feature/seed-generation` is based on merged Module 2; if a squash merge was used, check the actual files and tests. Run original tests before installation to establish baseline and compare database checksum afterwards. If dependency pins differ, inspect `backend/requirements.txt` before installing; preserve existing constraints, run `pip check`, and reconcile dependency conflicts rather than force an upgrade. Record the new dependency file in your installation workflow; it is separate so no existing dependency lock is overwritten. Do not stage unrelated test files.

```powershell
cd E:\MCPRed
python -m pip install -r backend/generation/requirements.txt
python -m pip check
python -B -m unittest discover -s tests -p "test_generation*.py" -v
python -B -m unittest discover -s tests -q
git diff --check HEAD
cd backend
python -B -m generation.demo
python -B -m generation.demo --fixture
```

The fixture test must run (not skip) on your repository with the existing SDK and sample fixture. The supplied synthetic demo does not start any process. `--fixture` launches only the trusted bundled fixture via existing discovery code, does tools/list only, and never writes the database. Stop if the actual fixture contract has changed; inspect it rather than executing an uploaded artifact.

After full local verification, use one additive offline-core commit on `feature/seed-generation`. No DB migration is required. Follow with any approved database adapter/preview work and review separately; do not expose expensive generation through the REST API until its resource isolation and admission model is agreed. No production or security sign-off is implied by passing the core tests.
