# R3 development audit

Run evaluate_r3.py --repetitions 3 then audit_r3.py with the research interpreter. The latter joins by ordered hashes, checks every adjacent decided result in both directions, then isolates candidate construction on the remaining development inputs. It never validates unsupported schemas by bypassing the guard.

| Development | R3.1 | R3.2 | R3.3 | R3.4 |
|---|---:|---:|---:|---:|
| D2 (761) |479|631|681|681|
| D3 (383) |218|266|300|300|

R3.4 returns analytical decisions first. For unknowns it checks structural budgets, vocabulary, dialect and metaschema, constructs finite supersets on both sides, validates and compares accepted sets. Pattern and/or format stopped 67 D2 and 70 D3 cases first. References or definitions stopped 5 and 3. Local and remote references are deliberately excluded. A separate construction-only pass shows that removing keyword gates alone would yield zero additional complete enumerations.

| First construction obstacle | D2 | D3 |
|---|---:|---:|
| Open object |32|27|
| String without enumerated values |23|10|
| Optional child construction failed |23|43|
| Object property cap |1|1|
| Integer cap |1|0|
| Cartesian cap |0|1|
| Preflight skipped |0|1|

These are conservative proof failures. Optional properties still admit present values. Open objects generally allow arbitrary extra keys. A constrained string can be finite, and the optional-child catch also masks budget failures. Neither message proves infinity. Caps restrict computation. Prioritize symbolic string and object reasoning over raising enumeration limits.

The mixed numeric union previously discarded uncovered integers. A nonnegative real branch plus all integers must include negative integers. The corrected reduction requires actual containment. The finite path now checks assumed 2020-12 prefixItems consistently, rejects legacy tuple items before validation, uses rational multipleOf on represented values, handles empty-string and empty-object bounds and tries finite allOf bounds after failed union construction. Decimal conversion remains guarded by the development harness. Exact arithmetic on already-rounded Python floats cannot restore original decimal literals.

The independent oracle labels 97 equivalent, 2 expanded and 1 restricted. The other 283 remain unlabelled. No agreement-based labels. Nine new tests exercise explicit mathematical sets and reversed directions. 43 focused, 250 full Python and 10 frontend tests passed. No held-out outcomes used.
