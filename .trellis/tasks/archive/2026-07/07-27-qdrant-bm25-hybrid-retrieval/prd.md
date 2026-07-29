# BGE-M3 Qdrant hybrid sparse retrieval

## Goal

Add persistent Chunk-level BGE-M3 learned sparse recall to the current
Qdrant-backed retrieval pipeline so Chinese lexical relevance complements dense
semantic recall without changing the existing entity and relation route
semantics.

## Background

- Production retrieval has three logical routes: `direct`, `entity`, and
  `relation`; `mix` interleaves their Chunk candidates and performs one final
  Cohere/local-BGE rerank.
- The Qdrant adapter currently creates separate Chunk, Entity, and Relation
  collections, each with one unnamed dense vector. It does not yet expose a
  sparse-vector collection contract.
- SQLite remains authoritative for workspace isolation, active source/document
  generations, vector pointers, publication fencing, and retrieval-cache
  invalidation even when Qdrant is the vector backend.
- The installed `qdrant-client` is 1.18.0 and exposes sparse vectors, prefetch,
  and RRF query types.
- The official BGE-M3 implementation can return `dense_vecs` and
  `lexical_weights` from one encoder call, supports more than 100 languages,
  and defines sparse relevance as learned weights over shared tokenizer terms.
  This is learned sparse lexical retrieval, not traditional BM25, and must not
  be combined with Qdrant's BM25 `Modifier.IDF`.
- The current OpenAI-compatible embedding port returns only dense float arrays;
  it cannot receive BGE-M3 `lexical_weights`. Local learned-sparse inference
  therefore requires a new FlagEmbedding-backed port or a provider-specific
  API that explicitly returns sparse weights.
- The official BGE-M3 model is 569M parameters and approximately 2.27 GB. The
  development machine has an RTX 4060 Laptop GPU with 8 GB VRAM and 15.8 GB
  system RAM, which is suitable for bounded FP16 inference. `torch`,
  `transformers`, and `FlagEmbedding` are not currently installed.
- `.venv/` is ignored by Git. The user requires the pinned BGE-M3 model and its
  Python dependencies to live below `.venv/` rather than a global user cache.
- The user selected BGE-M3 learned sparse retrieval and explicitly rejected
  Jieba plus traditional BM25 for the production path.
- The user selected local BGE-M3 as the sole production embedding runtime. It
  replaces the current remote OpenAI-compatible dense embedding path and emits
  Chunk dense+sparse plus Entity/Relation dense vectors.
- The production device policy is strict: `cuda` is the default and readiness
  fails when CUDA/model initialization is unavailable. CPU inference is allowed
  only when the operator explicitly configures `cpu`; there is no silent CUDA
  to CPU fallback.
- Current application startup builds a dependency graph per workspace. A local
  BGE-M3 instance must therefore be owned above workspace runtimes and shared;
  constructing one model per workspace would duplicate GPU memory and is
  forbidden.
- The selected deployment is an in-process model singleton owned by FastAPI
  lifespan, shared by all workspace runtimes through one bounded inference
  queue. The application runs with exactly one Uvicorn worker; a dedicated
  embedding service is deferred.
- During task execution, install the required Python packages into the current
  project `.venv` and download the pinned BGE-M3 assets directly beneath
  `.venv/models/bge-m3/`. Also retain a reproducible project command for fresh
  environments; operators do not run it on every application start.
- Rollout is non-destructive. Create versioned v2 Qdrant collections for Chunk
  hybrid vectors and Entity/Relation dense vectors, rebuild and validate them,
  then switch configuration. Retain all v1 collections unchanged for rollback.
- Full v2 rebuild is an explicit administrator action through the existing
  reindex workflow. Ordinary startup never starts a GPU-heavy rebuild; it only
  validates model/collection compatibility and migration readiness.
- Retain the OpenAI-compatible remote embedding adapter and its v1 configuration
  as an explicit rollback backend for the v1 collections. Local BGE-M3 remains
  the default and makes no remote embedding calls.
- A collection/backend rollback also requires restoring the authoritative SQL
  active-generation and vector-pointer baseline captured before v2 cutover;
  changing environment variables alone is not a complete rollback.
- Migration uses an explicit maintenance window. RAG/Agent reads and document
  ingestion writes are unavailable while the v2 rebuild, validation, cutover,
  or rollback is active; authorized maintenance/status operations remain
  available. Zero-downtime dual-write migration is out of scope.

## Requirements

- Add persistent BGE-M3 learned sparse vectors for active Chunk content in
  Qdrant. Entity and Relation recall remain dense-only in this task.
- Replace production uses of the remote OpenAI-compatible embedding client with
  one local BGE-M3 runtime. A single bounded encoding call must return both
  representations when Chunk sparse output is requested; it must not run the
  transformer twice for the same text batch.
- Share exactly one local model runtime and bounded inference coordinator across
  every workspace in one application process. Workspace-specific repositories,
  vector filters, caches, and publication state remain isolated.
- Reject unsupported multi-worker configuration before serving traffic. Close
  the shared model runtime only after every workspace runtime has stopped.
- Rebuild Chunk, Entity, and Relation vectors under a new immutable local-model
  identity. Never query new local embeddings against collections populated by
  the old remote embedding path, even when both advertise `BAAI/bge-m3` and
  1024 dimensions.
- Use named `dense` plus named `sparse` vectors in the Chunk v2 collection and a
  named `dense` vector in Entity/Relation v2 collections. Do not mutate the
  existing one-unnamed-dense v1 schemas.
- Treat learned sparse retrieval as a recall method inside the logical `direct`
  route. Fuse direct dense and direct sparse ranks with RRF before the existing
  cross-route fusion.
- Preserve existing `direct`, `entity`, `relation`, and `mix` API semantics and
  perform only one final rerank after route fusion.
- Keep dense and learned-sparse scores separate in diagnostics; never add their
  raw scores directly.
- Enforce `workspace_id` on every Qdrant sparse write, query, lookup, and delete,
  then validate candidates against authoritative active SQL pointers.
- Stage and publish sparse records consistently with the current
  source-generation lifecycle. Failed or unpublished generations must never
  become visible.
- Extend the existing admin reindex coordinator with explicit v2 progress,
  cancellation, retry, count/parity checks, and a final cutover gate. Do not
  switch any read path merely because some v2 records exist.
- Enter maintenance mode before capturing the pre-cutover SQL baseline. Reject
  concurrent document upload, deletion, reindex, RAG, and Agent traffic until
  v2 validation succeeds or rollback restores the baseline.
- Support fail-open direct recall: a sparse failure retains dense results and a
  dense failure may retain sparse results, with sanitized degradation
  diagnostics.
- Install Python dependencies into the project `.venv`. Pin the BGE-M3 model at
  `.venv/models/bge-m3/`, record an immutable model revision, and prohibit normal
  indexing/query traffic from downloading assets implicitly.
- Run the reproducible installer as part of this task so the shared development
  environment is ready when implementation finishes. Normal application startup
  only validates and loads the installed files.
- Add explicit settings for learned-sparse enablement, collection/vector
  identity, model identity/revision/path, device, batch limits, candidate limit,
  and RRF parameters. Include all result-affecting identities and parameters in
  retrieval-cache keys and evaluation reports.
- Default the local model device to strict `cuda`. Validate CUDA and model load
  before serving traffic. Accept explicit `cpu` for development/offline work,
  but never change devices automatically after startup or runtime failure.
- Do not apply Qdrant `Modifier.IDF` to BGE-M3 learned sparse vectors.
- Preserve Chroma compatibility as a dense-only fallback; selecting Chroma must
  not construct or query Qdrant sparse infrastructure.
- Validate embedding backend and collection schema as one compatible profile:
  `local_bge_m3` may select only v2 model identities, while
  `openai_compatible` rollback may select only the matching v1 identities.
- Do not change the current 800-token/100-token-overlap Chunk policy as part of
  the learned-sparse experiment.

## Acceptance Criteria

- [x] Qdrant startup validates or creates a versioned Chunk learned-sparse
      schema with an explicit rollback path for the existing dense collections.
- [x] v2 collection validation requires exact vector names, local model
      identity/revision, dimension, distance, kind, schema version, and sparse
      configuration; v1 collections remain byte-for-byte untouched.
- [x] A rollback validation test proves the remote backend, v1 collection
      identities, and captured SQL pointer baseline are restored together; mixed
      backend/schema configuration fails before traffic is served.
- [x] Production indexing and retrieval use one local BGE-M3 runtime and make no
      OpenAI-compatible embedding request.
- [x] Multiple configured workspaces share one model instance and one bounded
      inference queue without leaking workspace data or duplicating GPU memory.
- [x] Startup rejects a configured multi-worker deployment with a safe
      configuration error; the documented local command uses one worker.
- [x] A CUDA-configured deployment fails readiness with a safe diagnostic when
      CUDA/model initialization is unavailable; an explicitly CPU-configured
      deployment is covered by bounded offline tests.
- [x] Chunk encoding returns aligned dense and sparse records in one batch;
      Entity and Relation encoding returns aligned dense records from the same
      pinned model revision.
- [x] A full versioned reindex cuts over Chunk, Entity, and Relation collections
      together; partial or mixed-model generations remain invisible.
- [x] Startup with incomplete v2 migration reports not-ready without launching
      reindex; an authorized admin action starts/resumes the bounded rebuild.
- [x] Maintenance-mode API tests prove RAG/Agent and document writes are blocked
      while authorized status/cancel/rollback operations remain available.
- [x] Index, update, tombstone, failed publication, retry, GC, stale-pointer
      refill, and workspace-isolation tests cover learned-sparse records.
- [x] `direct` and `mix` can retrieve sparse-only hits, dense-only hits,
      and overlapping hits with deterministic RRF ordering and deduplication.
- [x] Explicit `entity` and `relation` retrieval behave as before.
- [x] Retrieval diagnostics identify `dense` versus `sparse`, their original ranks,
      RRF contribution, degradation, and final rerank movement without exposing
      physical IDs or provider internals.
- [x] Offline tests prove normal query/index paths make no network download and
      fail safely when required local BGE-M3 assets are absent.
- [x] The task's installation command completes against the project `.venv`,
      records the pinned revision, and a second run exits idempotently without
      downloading the model again.
- [x] Evaluation compares direct dense, learned sparse, direct hybrid, current mix, new
      mix, and new mix plus rerank using Recall@K, Precision@K, NDCG@K, MRR,
      no-result accuracy, and latency.
- [x] Ruff, mypy, backend tests, frontend checks, Alembic round trip, and the
      project retrieval performance gate pass.

## Out of Scope

- Learned-sparse indexes for Entity or Relation records.
- Jieba, HanLP, FastEmbed BM25, or a traditional BM25 production path.
- Changing Chunk boundaries or introducing semantic/LLM chunking.
- Replacing the existing Cohere/local-BGE reranker.
- Query rewrite or heuristic rerank-skipping rules.
- Zero-downtime dual-write or online collection migration.

## Notes

- GitHub evidence: `FlagOpen/FlagEmbedding` (11,987 stars, MIT, active
  2026-04-22) provides the official `dense_vecs` and `lexical_weights` outputs;
  `qdrant/qdrant-client` (1,336 stars, Apache-2.0, active 2026-07-24) provides
  Sparse Vector and RRF APIs.
