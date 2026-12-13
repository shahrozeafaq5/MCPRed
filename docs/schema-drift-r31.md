# R3.1 — Common-fragment dialect adaptation

R3.1 adds a separate comparator without changing R1/R2, production routes, database, or generation. It recognizes the official Draft 6, Draft 7, 2019-09 and 2020-12 meta-schema identifiers (with or without an empty fragment). Missing `$schema` keeps the existing assumed 2020-12 policy. It normalizes only the root marker for the existing bounded R2 parser. Its analytical comparison applies only to R2's shared explicitly typed scalar/object/homogeneous-array fragment. Original comparison hashes are computed before projection; original inputs are unchanged. No schema references are retrieved. Unknown dialects, Draft 4, custom keywords, unsupported constraints, tuple arrays, patterns and format remain undecided. Draft 4 has different integer and exclusive-bound semantics; general numerical types and unions are future research, not implemented here. This is not complete metaschema validation or general cross-dialect translation.

Official references: https://json-schema.org/draft-06/json-schema-release-notes ; https://json-schema.org/draft/2019-09/release-notes ; https://json-schema.org/draft/2020-12/release-notes .

Run from repo root with the existing research environment:

    .\.venv-research\Scripts\python.exe -B -m unittest discover -s tests -p "test_schema_drift*.py" -v
    .\.venv-research\Scripts\python.exe -B research/schema_drift/evaluate_r31.py --repetitions 3

The runner imports the existing frozen baseline evaluator, checks frozen dataset and engine hashes, checks archived R2 results against fresh results, and analyzes only D2/D3 development records. It saves new reports in the ignored local directory. Previously labelled cases are not independent new evidence. Archived IBM decisions are reused for agreement only, not a fresh performance comparison. No held-out evaluation is run. The five cross-split schema hash overlaps still require a predefined exclusion policy before final evaluation. Compare coverage and matched-case timing, not unlabelled accuracy. Report any regressions, then commit only the four new files.
