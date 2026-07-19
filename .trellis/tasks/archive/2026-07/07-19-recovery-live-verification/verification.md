# Verification Record

## Offline recovery matrix

- SQL boundaries: begin, chunk write, graph staging, `VECTOR_WRITTEN`, before publish.
- Derived-vector boundaries: embedding plus chunk/entity/relation upsert, flush, and readback.
- Crash points: after vector write, before publish, and after the atomic commit.
- Additional paths: document lease loss, cancellation, GC failure/backoff, stale GC leader,
  workspace isolation, stale pointer refill, optional collection degradation, direct collection
  loss, and authorized recovery API redaction.
- Restart assertions use a migrated temporary SQLite database, close the faulting repository,
  open a new repository, run recovery, and compare active generation, complete pointer mapping,
  terminal generation state, and SQL-authoritative chunk text.

## Live smoke boundary

- Marker: `live`.
- Required pytest option: `--run-live`.
- Required environment gate: `RUN_LIVE_SMOKE_TESTS=true`.
- Required provider groups: `EMBEDDING_*`, `LLM_*`, and `COHERE_*`.
- `uv run pytest -m live` without the option returns the documented prerequisite error.
- `--run-live` with the gate disabled fails before provider client construction.
- No real live provider call was executed in this verification session.

## Final results

- Backend: `uv run ruff check .` and `uv run mypy src` passed;
  `125 passed, 3 skipped` (live only), with one existing Starlette/httpx warning.
- Ruff excludes Trellis-managed `.trellis` scripts while checking the application entrypoint,
  migrations, `src`, and `tests`.
- Frontend: format, lint, typecheck, `12 passed`, and production build passed.
- Migration: `20260719_reindex_claim_fencing (head)`.
- `git diff --check`: passed.
- Changes intentionally remain uncommitted for user review.
