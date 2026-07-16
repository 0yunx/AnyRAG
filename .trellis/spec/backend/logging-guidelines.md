# Backend Logging Guidelines

Use Python logging until a project-wide structured logger is adopted. Configure handlers once at application startup; modules use named loggers and never configure handlers.

Every API-triggered ingestion/query event carries a request or correlation ID. Prefer stable fields such as event, document_id, collection, provider, chunk_count, and duration_ms.

- DEBUG: local diagnostics, normally disabled.
- INFO: lifecycle events and successful summaries.
- WARNING: recoverable degradation/retry.
- ERROR: failed operation, with exception information at the handling boundary.

Log document IDs, provider names, counts, durations, safe codes, and source paths relative to fixed `data/documents/` in the MVP. Never log .env values, tokens, credential-bearing URLs, raw documents/prompts, or whole provider payloads. Avoid print() in application modules; the current main.py print is only a scaffold.
