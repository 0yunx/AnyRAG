# Recovery and Live Verification Matrix

## Goal

Prove safety contracts with deterministic offline failure injection and explicit opt-in live
provider smoke tests.

## Requirements

- Inject failures at every generation transition and SQL/Chroma boundary.
- Cover crash-after-vector-write, before publish, after commit, lease loss, GC failure,
  cancellation, stale pointer, and collection loss.
- Keep default tests offline with temporary stores and deterministic fakes.
- Add explicit live markers/environment gates; never run live tests by default.

## Acceptance Criteria

- Every injected crash reaches a valid terminal state and preserves the prior active version.
- GC and stale workers cannot affect active queries.
- Default pytest never accesses provider credentials.
- Disabled live tests fail with clear prerequisite messaging.
