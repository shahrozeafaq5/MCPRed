# Offline seed examples in the dashboard

Open a stored tool profile to see its original schema, compatibility and generation history. The frontend reads availability from GET /generation/seeds/{run_id}/{profile_id}. POST on the same path accepts an empty object. The earlier arithmetic POST URL is retained for existing clients.

The service checks the stored association, complete fixture provenance, current fixture file digest, local declared schema and tool metadata fingerprint. Inspecting the repository fixture declarations does not invoke any tool. Uploaded artifact profiles are visible through their artifact discovery snapshots and remain inspection-only.

The action uses the existing generator with an empty manifest, zero probes and at most eight examples. Persistence verifies the result, deduplicates candidate content and creates one observation per successful submission. The returned run shows example count, stop reason and limitations. Unsupported schemas and batches with zero valid examples return diagnostics. Generation storage must already be installed. There is no migration in this change.
