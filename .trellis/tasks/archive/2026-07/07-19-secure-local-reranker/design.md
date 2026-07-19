# Design

Keep installation outside `FallbackReranker`. An admin-only installer validates an immutable
allowlist manifest, downloads to a sibling temporary directory, verifies all expected files,
then moves the result into an immutable version directory and atomically replaces a small
`current.json` pointer. The runtime loader resolves only that pointer, so concurrent queries keep
using a complete previous version until publication succeeds. Download and hash loops check a
thread-safe cancellation event; cancellation returns only after the task and its explicit
temporary-file cleanup finish. Because repository and revision are fixed, a verified current
installation makes later install requests idempotently return `ready` without creating a new
version.
