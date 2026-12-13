# MCPRed R3.2-R3.4: numerical, compositional and finite-domain schema comparison

This checkpoint adds three explicitly versioned offline research engines. R1, R2 and R3.1 remain frozen.

## R3.2 — numerical domains

`schema_drift_r32` adds `number` intervals and integer/number inclusion using exact `Fraction` arithmetic over the Python numeric values supplied to the engine. Integer bounds are rounded to the exact admissible integer endpoints. Numeric `multipleOf` is deliberately not handled analytically; it abstains.

## R3.3 — unions and intersections

`schema_drift_r33` adds explicit type arrays, nullable types, `anyOf` and a conservative scalar `allOf` intersection. General overlapping union coverage, structural intersections, `oneOf`, `not`, and untyped assertion combinations are not claimed analytically.

## R3.4 — exact finite fallback

`schema_drift_r34` first tries R3.3. If the analytical engine abstains, it may enumerate a complete finite candidate superset and validate every candidate with the validator selected for the root dialect. It never samples. The fallback supports finite enum/const domains, booleans, null, bounded integers, numeric singletons, closed finite objects and bounded arrays with finite item domains. `allOf` can use any finite conjunct as a complete candidate bound; `anyOf`/`oneOf` require all branches finite unless another explicit finite type bound exists.

The fallback rejects all references (including local references), regular-expression patterns, format assertions, unknown dialects and candidate spaces exceeding fixed budgets. It does not access the network.

## Important semantic limits

- JSON Schema numbers arrive as Python `int` or `float`; floats are interpreted as their exact binary rational value. The upstream HISTOR loader only converts a Decimal to float when that conversion is exact. Original schema hashes remain based on the original frozen data.
- An untyped schema with no assertions is `true` (unconstrained). Untyped assertions that require mixed-instance-type reasoning abstain unless finite fallback proves a complete finite domain.
- A bounded integer domain is finite. A non-singleton `number` interval is infinite, even if its endpoints are bounded.
- `oneOf` means exactly one branch; it is not treated as `anyOf`.
- Finite fallback is exhaustive only when candidate generation proves a superset of all accepted instances. It is not random fuzzing or bounded sampling.
- `unknown` means the implementation cannot prove both directional inclusion results within its supported fragment and budgets.
- The development evaluator reuses the pre-existing independent finite-domain oracle to expand labels where it can prove complete finite envelopes. This oracle is separate from R3 and IBM; unresolved cases remain unlabelled.
- The evaluation reports R3.2, R3.3 and R3.4 separately as an ablation sequence, compares against archived IBM decisions for agreement only, and checks that no frozen R3.1 decisions are silently lost or changed.

## Install and test

From the repository root:

```powershell
python apply_schema_drift_r3.py
python apply_schema_drift_r3.py --apply
.\.venv-research\Scripts\python.exe -B -m unittest discover -s tests -p "test_schema_drift_r3.py" -v
.\.venv-research\Scripts\python.exe -B research/schema_drift/evaluate_r3.py --repetitions 3
```

The evaluation reads only development schemas. It checks frozen D1/D2/D3 files and R1/R2/R3.1 source fingerprints. It writes `research/schema_drift/local/r3-summary.json` and `r3-results.json`; these local outputs must remain untracked.

## No automatic commit

Review all reports, test results and diffs before staging. Held-out evaluation is a separate, later checkpoint after the final R3 implementation and protocol are frozen.
