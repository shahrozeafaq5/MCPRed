# R1 — Offline semantic schema comparison (development prototype)

## Objective

Compare the accepted JSON instance sets of two stored declarations independently of server implementation. This standalone addition does not connect to an MCP server, generate candidate inputs, modify persistence, expose HTTP routes or perform security testing. Existing fingerprints remain unchanged. A future integration would require inspecting current discovery contracts.

`compare_schemas(old, new)` returns directional inclusion and a label:

| Label | Meaning |
|---|---|
| identical | Both supported acceptance sets are equal and locally canonicalized schema bytes match |
| equivalent | Acceptance sets equal, but canonicalized declaration bytes differ |
| expanded | Old is a proper subset of new |
| restricted | New is a proper subset of old |
| incomparable | Neither set contains the other (may overlap or be disjoint) |
| unknown | Unsupported fragment, invalid input or structural budget exceeded; no inclusion decision |

An empty acceptance set is a subset of every set. The result exposes `old_unsatisfiable` and `new_unsatisfiable` for supported cases. `old_hash` and `new_hash` are local comparison identities, not persisted discovery fingerprints. Input-set expansion is not proof of increased runtime capabilities or security risk.

## Supported fragment

Assumes Draft 2020-12 when `$schema` is absent; explicit other dialects abstain. Root must be an explicitly typed object with flat scalar properties, `required`, and boolean `additionalProperties` (default true). Scalar types integer, string, boolean and null. Supports numeric inclusive/exclusive bounds on integer declarations, string length bounds, scalar enum and const, and recognised annotations. Integers are interpreted as mathematical integer values under the parsed Python numeric representation; integer bounds are rounded in the appropriate direction. Numeric enum equality distinguishes booleans from numbers but treats 1 and 1.0 as equal. Unknown keywords, references, arrays, nested objects, unions, conditionals, patterns, formats, number declarations and multipleOf abstain. No reference retrieval. This is not a complete JSON Schema solver. The parser is intentionally conservative; unsupported does not mean invalid.

Inclusion for independent object fields requires compatible required sets and per-property domains, accounting for open/closed extra properties and empty domains. Scalar inclusion uses interval containment or finite-set inclusion. Only supported unsatisfiability is reported, not an inference from failed generation.

Limits: 64 KiB encoded and preliminary raw-text budgets, 2048 structural nodes (keys included), depth 12, 4096 characters per string, 64 properties/required names/enum entries and safe finite numeric representations. No process-level resource guarantee; temporary serialization may exceed the encoded size threshold before rejection. No claim of exact mathematical semantics for arbitrary decimal lexemes beyond the parsed Python representation.

## Run

From repository root, with existing virtual environment activated:

```powershell
python -B -m unittest discover -s tests -p "test_schema_drift.py" -v
Push-Location backend
python -B -m discovery.schema_drift_benchmark
Pop-Location
```

## Development evidence

40 labelled benign pairs: 32 supported and 8 intentionally unsupported. Exact-match-only baseline compares the same local canonical bytes; it can identify matching declarations but abstains on differences. It is a simplified proxy for fingerprint-only comparison, not a measurement of the repository's existing implementation. The semantic checker correctly labelled 32/32 supported cases and abstained on 8/8 unsupported ones. Baseline identifies 4/32 supported pairs. Supported-case decision coverage and exact-label accuracy (abstentions counted as not correct) change from 12.5% to 100% (+87.5 percentage points). This is an in-development test set designed for the fragment, not a held-out or real-world benchmark, nor evidence of superiority to existing semantic checkers. Eight unit tests include a separate finite-domain oracle: 24 closed schemas, 576 ordered schema pairs, inclusion computed with an independent Draft202012Validator over all possible accepted instances in the finite domain. Test counts do not measure research novelty.

Next research step: freeze this version, prepare independently labelled holdout pairs with broader schema features, and compare with an established compatibility implementation. Report supported-case accuracy, decision coverage, false equivalence/inclusion claims, unsupported/invalid abstentions and runtime separately. Do not silently upgrade unknown into safe/compatible. Preserve exact identities and semantic results separately.

Relevant prior work: Habib et al., *Finding Data Compatibility Bugs with JSON Subschema Checking*, ISSTA 2021, DOI 10.1145/3460319.3464796. JSON Schema Draft 2020-12: https://json-schema.org/draft/2020-12/ . The method here is a restricted educational implementation of established set inclusion concepts, not a novelty claim.
