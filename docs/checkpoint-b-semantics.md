# Bounded parameter semantics and fingerprint compatibility

Each tool has a 256 KiB budget for its derived parameter semantics. The budget allows ordinary nested tool descriptions while bounding the cost of repeating the same declaration at many reference sites. It applies separately to every tool. The original input schema remains available in the tool profile, including declarations that could not fit in the derived representation.

The extractor retains the existing depth limit of 24, traversal budget of 256 nodes, keyword inspection limit of 64, literal budget of 256 nodes per value, and text limit of 4,096 characters. Bounded selections from objects use key order. Arrays retain their supplied order. Exhausting the aggregate budget records `semantics_byte_limit` and yields `partially_supported`. Run coverage continues to describe whether MCP tool enumeration finished.

The canonical profile and discovery hash inputs and encoding still use format v2. An unchanged extraction therefore reuses its existing v2 profile and snapshot. A changed extraction supplies different evidence to the same hash function and creates a distinct profile and snapshot. Schema, MCP metadata, and provenance scope fingerprints retain their previous definitions.

Existing records remain readable. Deploying this change requires no migration. Historical normalization, if requested, needs an explicit migration: back up the database and use a copy to re-extract semantics from the original schemas, recompute profiles and snapshots per provenance scope, reconcile assessment and tool associations, and verify counts and timestamps before adopting the result. The existing v1/v2 migration policy still applies.
