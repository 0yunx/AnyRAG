# Design

Keep installation outside `FallbackReranker`. An admin-only installer validates an immutable
allowlist manifest, downloads to a sibling temporary directory, verifies all expected files,
and uses atomic rename. The runtime loader accepts only the published path.
