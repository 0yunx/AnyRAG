# Health, Admin, and Reindex Operations

## Goal

Expose complete operational state and explicit authorized maintenance workflows.

## Requirements

- Probe SQL, Chroma, provider dependencies, reranker, worker heartbeat, recovery backlog, and
  model installation as applicable.
- Keep concurrent timeout-bounded readiness: required failure 503, optional failure degraded 200.
- Protect detail, recovery, GC, rebuild, and batch reindex with admin token.
- Implement explicit resumable per-document reindex jobs; never run them at startup/query.
- Return sanitized progress, errors, and retry information.

## Acceptance Criteria

- Every dependency appears with required flag and sanitized status.
- Admin routes reject invalid tokens and redact secrets/stack traces.
- Reindex survives restart and records per-document partial success.
- Old clients omitting new fields continue to work.
