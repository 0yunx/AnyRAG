# Generation GC and Recovery Runtime

## Goal

Turn GC records and startup recovery into a safe leased cancellable runtime worker.

## Requirements

- Run bounded startup recovery and periodic recovery/GC after startup.
- Use a database GC lease and fencing token before processing jobs.
- Enforce minimum committed-version count and age retention.
- Recheck workspace, active pointer, rollback protection, and collection identity before delete.
- Record retries, backoff, sanitized errors, `GC_FAILED`, and rebuild-required state.

## Acceptance Criteria

- Only the fenced GC leader deletes jobs.
- Active and newest two committed versions are never deleted.
- Failed deletes retry without affecting active queries.
- Cancellation leaves no orphan worker task.
