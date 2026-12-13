# Checkpoint 3D — Offline benign conformance and reproducibility

This benchmark is a software-correctness check, not an evaluation of runtime security-effect discovery. It uses seven hardcoded, benign JSON Schema examples. It accepts no external schema, artifact, tool, resource or destination, and does not invoke tools, run mutation campaigns, use the database or access the network.

## Method

The cases cover an empty object, bounded integer, enumeration with an optional boolean, nested record, bounded unique array, contradictory integer constraints and an unsupported pattern. Five cases must produce an ordinary candidate, one must produce no valid candidate under contradictory constraints, and one must return unsupported. The manifest contains no resources; probe quota is zero. Each run uses the existing generator and a fixed configuration (at most eight candidates, 64 attempts, other defaults unchanged). Repetitions are limited to 1–10. One additional generation with reversed mapping insertion order checks order independence. Arrays retain their original order.

Each accepted argument is checked independently with `jsonschema.Draft202012Validator` on these fixed schemas. Empty result sets have no arguments to validate; the separate expected-outcome check prevents an empty result from passing a case that requires a seed. Identity uniqueness, reported limits and canonicalized exported output equality are also checked. The exported-output SHA-256 is a diagnostic checksum, not a replacement candidate fingerprint. It may change with generator/runtime versions. Timings use `perf_counter_ns`, report median and maximum generation time only, and exclude independent validation and reporting. They are not CPU deadlines or memory bounds. A `partial` result can pass if its bounded output satisfies the case's expectation; it does not mean exhaustive input coverage. The command exits 1 on a failed check; unexpected exceptions propagate.

## Local execution

From the repository root with the existing virtual environment:

```powershell
$before = (Get-FileHash backend/mcpred.db).Hash
python -B -m unittest discover -s tests -p 'test_generation_benchmark.py' -v
Push-Location backend
python -B -m generation.benchmark --repetitions 3
Pop-Location
python -B -m unittest discover -s tests -q
(Get-FileHash backend/mcpred.db).Hash -eq $before
```

Optional: save the benchmark JSON outside the repository with PowerShell `Out-File -Encoding utf8`. Keep environment versions and Git commit alongside any measurements. The report prints only case-level metrics and hashes, not argument payloads. The existing `test_generation_fixture.py` covers repository-bundled discovery integration; the benchmark does not start that fixture itself. Confirm the fixture test actually ran and no tests were skipped when reviewing the full suite.

## Interpretation

These cases are a small regression corpus. They provide no evidence of superiority to security testing baselines, hidden-effect recall, runtime coverage or ability to discover vulnerabilities. No adaptive scheduler or execution interface is added here. Production CPU/memory isolation and the previously identified storage integrity gap remain separate tasks. No database migration is required.
