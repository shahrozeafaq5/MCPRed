# Static schema-drift research collection

Run from the repository root with Python 3.11 or later:

    python research/schema_drift/collect.py
    python -m unittest discover -s research/schema_drift -p "test_*.py" -v

The collector reads the existing four files in dataset/ and the existing schema-comparison-results.json. It needs no network, MCP SDK, schema engine or server process. Local JSON outputs stay in research/schema_drift/local/. The tracked collection-manifest.json contains output checksums, eligibility and exclusion counts, split sizes and schema-keyword occurrences. A successful rerun replaces the local outputs.

## Source and rights

HISTOR, alexar76, [snapshot-2026-10-20](https://huggingface.co/datasets/alexar76/histor-mcp-tool-definitions/tree/snapshot-2026-10-20), revision ad1eb854282d88849246b894a2b0325d7f9ce3c1. The local manifest Git blob matched the published resolve endpoint ETag 5ec0a31612e50aba3b8afca37c5969b10ebd785b; the collector pins its SHA-256 and verifies compressed archive SHA-256 values. This is content verification, not independent verification of HISTOR's signed observation chain.

The snapshot manifest and repository metadata declare CC-BY-4.0. Credit HISTOR and link the source, snapshot and license when publishing derived analyses. Collection, selection, splitting and serialization are downstream changes. Per-server licenses and third-party rights in declaration prose have not been cleared. Distribute the collector and aggregate statistics only; keep records, historical examples, descriptions and archives local pending rights review.

## Cohorts

* D1 is a byte-for-byte local copy of the original 528-comparison finite-domain synthetic benchmark. Its original labels and engine outputs are retained solely as the existing baseline.
* D2 joins a server's current toolSetDigest to the archived toolset. A record keeps its server and tool identity, last observation time, current subject/toolset digests, snapshot versions, source page, input schema and derived schema hash.
* D3 follows published changes from fromToolSetDigest to toToolSetDigest, joins by exact unique tool name within each endpoint and requires unequal schema hashes. No inference from similar names or calendar proximity. Missing endpoints, additions, removals and description-only changes outside inputSchema cannot establish a pair. Annotation changes inside inputSchema qualify. Observation time belongs to the transition; snapshot version fields do not identify the historical releases. Historical release versions and independent semantic labels are unavailable. Every D3 pair is explicitly unlabelled.
* The safety filter excludes flagged, skipped, delisted and unsuccessful server snapshots and sensitive server vocabulary. It requires a read-oriented tool name and ordinary application vocabulary and screens the entire selected declaration for sensitive text. This deliberately biases the sample toward public information retrieval. The filter is heuristic and does not certify safety or the behavior of any server. No tool is executed. Historical eligibility uses the current registry entry plus both endpoint declarations; there is no complete historical safety attestation.
* Duplicate tool names within a snapshot are ambiguous. Duplicate JSON keys or unparseable toolsets are excluded; missing schemas are never filled in. Boolean schemas, unknown keywords, references, annotations, array order and decimal values are retained. Stored JSON is reserialized with sorted object keys and ASCII escaping for hashing. It preserves JSON content, not original whitespace or escape spelling. The compressed archives remain the byte-level source.
* Sampling ranks servers and records using SHA-256 with fixed seed mcpred-histor-v1 and round-robins across servers. D2 deduplicates globally by schema hash; D3 by ordered before/after hash pair. Whole HISTOR server IDs are assigned to evaluation at hash modulo 5 equal to zero and otherwise to development, consistently across both cohorts. Server aliases or common packages under different registry IDs may still exist.
* Keyword statistics count occurrences at schema positions; property names and example values do not count. Unknown keywords are counted at their position, without interpreting their values. For D3 both endpoints contribute. Counts are descriptive and are not R2 compatibility predictions.

D3 is observational data. No verdict from MCPRed, IBM or the upstream diff summaries is ground truth. Independent verification is required before using pairs for accuracy evaluation.
