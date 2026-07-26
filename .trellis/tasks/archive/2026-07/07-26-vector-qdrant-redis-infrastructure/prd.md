# Upgrade vector and cache storage infrastructure

## Goal

Prepare AnyRAG to switch from Chroma to Qdrant only when Chroma becomes a
measured constraint, while keeping business workflows independent of either
backend. Add optional Redis caching for parser outputs and retrieval candidates
without making Redis a runtime availability dependency.

## Background

- Chroma remains the default vector backend. This task does not claim that the
  current workload requires a Qdrant migration.
- The project already has an async vector-store protocol, but composition and
  legacy workflow annotations still expose Chroma-specific types.
- Vector payloads already carry `workspace_id`; Qdrant must preserve and index
  this isolation boundary.
- The user has no MinIO deployment and explicitly removed MinIO from scope.
- Redis is optional, disabled by default, and must fail open.

## Requirements

### R1. Backend-neutral vector-store boundary

- Business workflows depend only on project-owned vector-store protocols and
  domain records.
- Chroma-specific construction, clients, queries, and errors remain inside its
  adapter and composition boundary.
- Runtime configuration selects `chroma` or `qdrant`; the default is `chroma`.

### R2. Qdrant adapter and collection contract

- Implement all current async vector-store operations: batch upsert, search,
  subset search, single/batch lookup, logical delete, physical delete, health,
  and flush.
- Keep one collection per vector kind (`chunk`, `entity`, `relation`) and share
  it across workspaces.
- Every point payload contains `workspace_id` and `logical_id`; both fields have
  keyword payload indexes.
- Collection metadata stores vector kind, embedding protocol, embedding model,
  dimension, distance metric, and schema version.
- Startup rejects incompatible existing collections before serving traffic.
- Empty batches are no-ops, workspace filters are mandatory, and malformed
  vectors fail before reaching Qdrant.

### R3. Chroma to Qdrant rebuild tooling

- Provide a resumable, bounded-batch CLI that reads compatible Chroma
  collections and upserts their points into Qdrant.
- The tool supports dry-run validation and reports per-collection counts.
- Direct copying is allowed only when embedding model, dimension, metric,
  vector kind, and schema version match the target identity.
- Incompatible or legacy indexes are rejected with a clear instruction to run
  the existing source reindex flow, which reparses and re-embeds authoritative
  source files.
- A failed or partial migration never changes the configured runtime backend.

### R4. Optional Redis parser cache

- Cache parser outputs, not uploaded bytes or final chunks.
- The parser cache key includes workspace, stable source ID, source content
  hash, parser ID, parser version, and cache schema version.
- Cache hits still run the current chunker so chunk-policy changes cannot reuse
  stale chunks.
- Cache values have configurable TTL and maximum serialized size.
- Redis errors and malformed cached values are treated as misses.

### R5. Optional Redis retrieval cache

- Cache `MixedRetrievalResult` candidates and diagnostics; never cache final LLM
  answers.
- Do not cache degraded retrieval results, so transient provider or vector-route
  failures are retried on the next request instead of surviving for the TTL.
- The key includes workspace, normalized question, retrieval mode and effective
  parameters, embedding model, keyword model, retrieval schema version, and an
  authoritative workspace index version.
- Successful index publication, update, deletion, or administrative rebuild
  advances that workspace index version so prior query-cache entries are not
  readable.
- Cache values have configurable TTL and maximum serialized size.
- Redis errors and malformed cached values are treated as misses.

### R6. Configuration and operational limits

- Redis and Qdrant credentials/endpoints come only from environment-backed
  typed settings and are never logged.
- Redis is disabled by default and fail-open when enabled.
- Parser and retrieval TTLs and per-entry size limits are bounded and
  configurable.
- Document the Redis deployment-side `maxmemory`/eviction requirement without
  mutating a shared Redis server through application code.
- No MinIO package, configuration, adapter, migration, or deployment artifact
  is added.

## Acceptance Criteria

- [x] Existing Chroma behavior remains the default and its focused tests pass.
- [x] No business workflow imports a concrete Chroma or Qdrant adapter type.
- [x] Qdrant adapter tests cover create/compatibility, batch upsert, update,
  search, workspace filtering, subset filtering, lookup, and both delete modes.
- [x] Qdrant collections expose the required metadata and keyword payload
  indexes.
- [x] Migration tests prove dry-run, pagination/batching, compatible copy,
  restart-safe upsert, and incompatible-index refusal.
- [x] Parser-cache tests prove key composition, hit/miss behavior, parser
  version isolation, TTL/size bounds, corrupt-value handling, and fail-open.
- [x] Retrieval-cache tests prove key composition, result round-trip, model and
  parameter isolation, workspace isolation, index-update/delete invalidation,
  TTL/size bounds, corrupt-value handling, and fail-open.
- [x] Settings tests prove Chroma default selection and optional Redis/Qdrant
  validation without requiring either service online.
- [x] Ruff, mypy, and the full pytest suite pass.

## Out of Scope

- Deploying or operating Qdrant or Redis.
- Automatically switching to Qdrant based on load.
- Caching final LLM answers, session state, distributed locks, or task queues.
- MinIO or any other object-storage integration.
- Deleting or rewriting existing Chroma indexes automatically.
