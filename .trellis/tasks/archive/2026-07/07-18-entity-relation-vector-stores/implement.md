# Implementation Plan: Entity and Relation Vector Stores

## 1. Preparation and Contracts

- [ ] Run `trellis-before-dev` and load backend, frontend, database, embedding/storage,
      ingestion, API, error, logging, and cross-layer specs.
- [ ] Record the affected package scope and keep LightRAG reference files read-only.
- [ ] When blocked by unclear behavior or an implementation error, inspect the matching code
      under `D:\Program Files\test\LightRAG\lightrag`, record the relevant file/function and
      invariant, and adapt it through AnyRAG-owned contracts without runtime imports or broad
      code copying.
- [ ] Define typed domain DTOs and errors for workspace, generation, graph evidence,
      aggregate records, vector records, retrieval diagnostics, health, and admin jobs.
- [ ] Add configuration parsing and `.env.example` entries with safe defaults and validation.

## 2. Async SQL Persistence

- [ ] Convert repository construction to async SQLAlchemy without hidden event-loop bridges.
- [ ] Add ORM models and an Alembic migration for authoritative chunks, entities, relations,
      source evidence, generations, pointers, leases, caches, GC/reindex jobs, and worker state.
- [ ] Implement transaction/CAS repositories and portable unique/foreign-key constraints.
- [ ] Implement workspace scoping and default-workspace resolution at the API boundary.
- [ ] Add repository tests for idempotency, fencing, state transitions, evidence recomputation,
      tombstones, and concurrent lease acquisition.

## 3. Vector Abstraction and Chroma

- [ ] Introduce an async project-owned vector protocol and DTOs; remove business-workflow
      dependence on raw Chroma/LlamaIndex types where possible.
- [ ] Implement chunk/entity/relation Chroma adapters using controlled thread offloading.
- [ ] Create explicit cosine collection identities and compatibility validation.
- [ ] Implement stable logical IDs, revisioned physical IDs, dimension validation, metadata
      limits, precomputed-vector search, get/delete/flush, and typed failures.
- [ ] Implement adaptive oversampling plus SQL active-pointer validation.
- [ ] Add deterministic fake adapter and Chroma integration tests in temporary directories.

## 4. Extraction, Normalization, and Aggregation

- [ ] Implement conservative entity normalization and undirected relation canonicalization.
- [ ] Implement Pydantic extraction schema and OpenAI-compatible structured extractor.
- [ ] Add bounded concurrency, classified retry/backoff, one schema repair, cancellation, and
      trace-safe error mapping.
- [ ] Implement extraction cache with model/prompt/schema invalidation.
- [ ] Implement evidence upsert, deterministic entity type voting, relation keyword/weight
      aggregation, description deduplication, threshold summary, and map-reduce summary.
- [ ] Test cross-chunk merges, A-B/B-A identity, retry idempotency, invalid endpoints, cache
      reuse, deterministic ordering, and description thresholds.

## 5. Generation Indexing and Deletion

- [ ] Convert document library/indexing/API calls to async operation.
- [ ] Implement the fenced publication protocol through `PREPARING`, `VECTOR_WRITTEN`, and
      `COMMITTED`, including read-back validation and pointer switching.
- [ ] Store SQL chunk text authoritatively and write rebuildable Chroma document copies.
- [ ] Implement tombstone document deletion and affected aggregate recomputation.
- [ ] Implement explicit resumable batch reindex jobs without startup/query model calls.
- [ ] Add failure injection at each SQL/Chroma boundary and verify old-version visibility.

## 6. Recovery and GC

- [ ] Implement startup recovery scan and periodic cancellable worker in FastAPI lifespan.
- [ ] Implement SQLite-compatible GC lease/fencing and worker heartbeat.
- [ ] Implement retention checks, active-pointer recheck, idempotent vector delete, exponential
      retry/backoff, terminal diagnostics, and rollback protection.
- [ ] Detect collection loss/incompatibility and create explicit vector rebuild jobs.
- [ ] Test abandoned leases, stale workers, orphan vectors, crash-after-vector-write,
      crash-after-commit, GC failure, cancellation, and multi-worker leader election.

## 7. Query and Fusion

- [ ] Add `retrieval_mode` and additive request/response DTO fields.
- [ ] Implement one-call JSON Schema keyword extraction, tolerant syntax parsing, normalized
      typed fields, caching, partial-route continuation, and direct-only fallback.
- [ ] Batch independent original/low/high query texts through one embedding request.
- [ ] Implement direct/entity/relation retrieval, SQL active validation, complete source
      mapping, authoritative chunk loading, route thresholds, and candidate limits.
- [ ] Implement round-robin mix fusion, chunk deduplication, complete route attribution, and
      non-comparable route-score preservation.
- [ ] Implement model-matched tokenizer injection, server/client budgets, staged allocation,
      final prompt recount, and source filtering.
- [ ] Test all four modes, partial keyword output, malformed/repaired output, stale-vector
      refill, route overlap, score thresholds, token truncation, and no duplicate embedding.

## 8. Reranker and Admin Operations

- [ ] Implement remote/local/unavailable reranker orchestration and structured status.
- [ ] Implement lazy local model loading with auto/CUDA/CPU selection and environment override.
- [ ] Implement admin-token authentication for download, rebuild, recovery, GC, and detail.
- [ ] Implement allowlisted pinned-revision model download with consent, progress,
      cancellation, temporary validation, and atomic publication.
- [ ] Test remote failure, local fallback, unavailable fallback, corrupt/incomplete downloads,
      cancellation, auth rejection, and secret redaction.

## 9. Health, API, and Frontend

- [ ] Implement concurrent timeout-bounded live/ready/detail health checks and required versus
      optional dependency status calculation.
- [ ] Preserve existing API behavior for clients omitting new fields.
- [ ] Update frontend schemas/client for retrieval, reranker, health, reindex, and download jobs.
- [ ] Add retrieval-mode segmented control and settings workflows for admin authorization,
      local model consent/progress/cancel, reindex progress, and degraded status.
- [ ] Add accessible loading, failure, empty, confirmation, and cancellation states.
- [ ] Test backward compatibility, health HTTP codes, redaction, frontend interactions,
      accessibility, responsive layout, and long-text containment.

## 10. Migration, Documentation, and Final Verification

- [ ] Preserve the old collection and expose `reindex_required`; never mutate its metric.
- [ ] Document schema, collection identities, call chains, compatibility, operations, recovery,
      model authorization, configuration, and explicit live-test setup.
- [ ] Run the PRD/spec compliance review and `trellis-check` quality gate.
- [ ] Record exact commands and results in task notes before requesting implementation review.

## Validation Commands

Default/offline:

```powershell
.\.venv\Scripts\python.exe -m ruff check src tests
.\.venv\Scripts\python.exe -m mypy src
.\.venv\Scripts\python.exe -m pytest
Set-Location src\frontend
pnpm lint
pnpm typecheck
pnpm test -- --run
pnpm build
pnpm format:check
```

Migration checks must include upgrade from the current schema into a temporary SQLite database,
fresh database upgrade, and ORM/Alembic metadata consistency. Live smoke tests require explicit
markers and provider environment variables and are never part of the default command.

## Risk and Rollback Points

- Async conversion touches existing repository, indexing, API, tests, and composition. Keep
  compatibility adapters temporary and remove them only after all call sites are async.
- Chroma has no cross-record transaction. Do not publish SQL pointers until physical record
  validation succeeds; never use cleanup as the publication mechanism.
- Aggregates span documents. A document generation cannot directly serve as an entity/relation
  active revision; recompute and publish affected logical records independently.
- Retained old revisions can crowd coarse retrieval. Validate active pointers in SQL, refill
  adaptively, monitor stale ratios, and keep GC bounded.
- Never delete multiple files/directories. Any required file deletion must target one explicit
  path and comply with the repository AGENTS.md restrictions.

## Start Gate

- [ ] User reviews/approves `prd.md`, `design.md`, and `implement.md`.
- [ ] Task remains `planning` until explicit implementation approval and `task.py start`.
