# R2 — Recursive offline schema compatibility

R2 is a separate checker so that R1 and its development benchmark stay frozen. It reuses R1's bounded JSON preflight, canonical comparison bytes, scalar-domain rules and supported annotation policy. It adds no runtime execution, input generation, API endpoints or database changes.

## Supported additions

- Nested explicitly typed objects: independent properties, required names, boolean additionalProperties (default true).
- Homogeneous explicitly typed arrays: `items`, `minItems`, `maxItems`. Absent `items` accepts all JSON instances. Items may be recursively supported schemas or booleans. Cardinalities must be nonnegative integral numbers.
- Boolean property schemas: true accepts any JSON instance; false accepts none. Root must remain an explicitly typed object.
- Empty nested domains propagate when a required property cannot be satisfied. An impossible item schema allows only the empty array unless a positive minimum length makes that array domain unsatisfiable.

For arrays with nonempty accepted domains, directional inclusion requires length interval containment and item-domain inclusion if the source admits nonempty arrays. If the source admits only empty arrays, item inclusion is irrelevant. For objects with nonempty domains, inclusion requires the target's required names to be guaranteed in the source, compatible additional property policies, and recursive inclusion for all named fields. Scalars retain R1 semantics. Different supported types are disjoint except for universal and empty domains.

Unsupported constructs (including regex patterns, references, unions, tuple arrays, contains, uniqueItems, schema-valued additionalProperties, object/array enums and const, cross-field constraints and non-integer number schemas) yield unknown even if a superficial decision might be possible. Unsupported does not mean invalid. Explicit non-2020-12 dialects are unsupported; absent dialect assumes 2020-12. Existing R1 structural and representation limits remain in force. These are not process isolation limits. This implementation only compares declared acceptance sets, not runtime behavior, security risk or implementation compatibility.

## Reproduce

From repository root:

```powershell
python -B -m unittest discover -s tests -p 'test_schema_drift*.py' -v
Push-Location backend
python -B -m discovery.schema_drift_r2_benchmark
Pop-Location
```

26 hand-labelled recursive development pairs, 21 supported and five intentionally unsupported. R1 abstains on all 21 supported recursive pairs, and R2 classifies all 21 correctly, retaining the five unsupported abstentions. Decision coverage on this targeted subset changes from 0% to 100%, a 100 percentage-point absolute change; relative improvement is undefined at a zero baseline. This is deliberately selected extension coverage, not evidence of general superiority. Eight new regression tests also verify R1 supported-case behavior, direction reversal, malformed schemas, limits and a separate independent exhaustive finite-domain oracle (22 closed finite schemas, 484 ordered pair comparisons, both directions checked using Draft202012Validator). These tests and the original eight pass in the standalone environment. Full repository testing remains necessary.

## Next evaluation

Freeze both implementations and package versions; evaluate on a separately curated, pre-labelled corpus with nontrivial unsupported and mixed cases, measuring overall and supported-case accuracy, abstention, incorrect inclusion claims and latency. Compare against an independently installed established compatibility library on its supported dialect; do not treat version/dialect mismatches as algorithm failures. Retain exact identities separately from semantic comparison. No novelty or superiority over existing semantic checking is established.
