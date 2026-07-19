# Entity and Relation Vector Stores

## Goal

Extend AnyRAG with independent entity and relation vector retrieval while preserving the
existing direct chunk retrieval path. Persist the knowledge graph and provenance in SQL,
keep embeddings in replaceable vector-store adapters, and provide crash-safe indexing,
query degradation, recovery, and operational controls.

## Background

- The target repository already has Markdown loading/chunking, OpenAI-compatible BGE-M3
  embeddings, one Chroma-backed LlamaIndex chunk collection, SQLite document metadata,
  FastAPI endpoints, and a React frontend.
- The target repository has no entity/relation extractor or knowledge-graph persistence.
- LightRAG is a read-only behavioral reference. Do not modify it, import `lightrag`, or copy
  its large orchestration modules.
- When an AnyRAG implementation detail is unclear or an error cannot be resolved from the
  target repository alone, inspect `D:\Program Files\test\LightRAG\lightrag` as the primary
  behavioral reference. Identify the relevant invariant, data flow, and failure behavior,
  then reimplement that behavior through AnyRAG's own interfaces and directory structure.
- Existing target entry points include:
  - `src/backend/workflows/document_indexing.py`
  - `src/backend/persistence/repository.py`
  - `src/backend/vector_store/chroma_store.py`
  - `src/backend/embeddings/openai_compatible.py`
  - `src/backend/workflows/rag_answer.py`
  - `src/backend/api/app.py`

## Requirements

### R1. Storage boundaries

- Use async SQLAlchemy (`AsyncEngine` and `AsyncSession`) end to end for persistence.
- Guarantee SQLite operation in this task while using portable SQLAlchemy types and
  constraints that do not preclude a future MySQL adapter.
- SQL is authoritative for chunks, entities, relations, provenance, versions, leases, GC,
  and active vector pointers.
- Add ORM-backed `chunks`, `entities`, `relations`, `entity_chunks`, and `relation_chunks`
  storage. The association tables retain complete source mappings.
- Chroma documents are rebuildable copies; final chunk text must be loaded from SQL after
  active-version validation.
- Add `workspace_id` to all persistence, cache, lease, generation, vector pointer, and GC
  boundaries. The current runtime defaults to workspace `default`.

### R2. Vector stores and identity

- Define a project-owned async vector-store protocol and implement Chroma only in this task.
- Maintain three independent cosine collections: chunk, entity, and relation.
- Collection metric and embedding identity are immutable. A model, dimension, metric, or
  schema change creates a new collection and requires explicit reindexing.
- A stable logical entity ID is `ent-{stable_hash(normalized_name)}`.
- A stable logical relation ID is `rel-{stable_hash(canonical_source + canonical_target)}`.
- Chroma physical IDs include a generation or aggregate revision. SQL atomically maps each
  logical ID to its currently published physical ID.
- Entity and relation stores support async idempotent `upsert`, `search` with a precomputed
  embedding, `get_by_id`, `get_by_ids`, `delete`, and `flush` operations.
- Search results return stable logical `record_id`, similarity score, and metadata. Passing
  a precomputed query embedding must never call the embedding model again.
- Validate 1024-dimensional finite BGE-M3 vectors and raise a diagnostic error on mismatch.
- SQL stores all source IDs. Chroma metadata stores at most 200 source IDs by default plus
  `source_count` and `sources_truncated`; KEEP/FIFO is configurable.
- Chunk/entity/relation score thresholds are independently configurable and initially
  disabled in `.env.example` until calibrated.

### R3. Normalization and aggregation

- Normalize entity identity with Unicode NFKC, trimmed/collapsed whitespace, and casefolded
  identity input while retaining an original display name.
- Do not infer aliases, translations, abbreviations, or fuzzy identity merges.
- Treat all relations as undirected in this schema version. Sort normalized endpoints before
  computing keys so A-B and B-A share one relation ID.
- Keep one current aggregate row and one current vector per logical entity/relation. Per-chunk
  evidence is relational provenance, not a separate vector record.
- Entity type uses deterministic majority voting. Relation keywords use normalized,
  deduplicated, deterministically ordered set union.
- Relation weight counts only new source-chunk evidence; retrying the same chunk cannot
  increment weight. Removing evidence recomputes weight.
- Deleting a chunk/document recomputes affected aggregates. An aggregate with no active
  sources receives a logical tombstone and no active vector pointer.

### R4. Extraction and summarization

- Reuse the existing OpenAI-compatible LLM configuration for entity/relation extraction.
- Use a structured Pydantic schema. Every relationship endpoint must reference an entity
  extracted from the same chunk and must have text evidence.
- A dangling relation gets one schema-repair call; if still invalid, the chunk and generation
  fail rather than silently dropping or inventing data.
- Run extraction with configurable bounded async concurrency. Preserve deterministic chunk
  ordering during aggregation.
- Retry transient timeout/rate-limit/5xx failures twice with exponential backoff and jitter;
  allow one schema repair; fail immediately on authentication, configuration, or permanent
  content errors.
- Cache validated extraction output by chunk text hash, extractor model, prompt version, and
  schema version. Revalidate cache entries and attach the current chunk provenance on use.
- Entity and relation descriptions share one summarization implementation:
  - deduplicate first;
  - empty returns empty/fallback and one item returns directly;
  - below both count and token thresholds, join deterministically;
  - defaults: force summary at 8 descriptions, summary at 1200 tokens, map-reduce context
    size 12000 tokens;
  - use map-reduce above the context limit;
  - only descriptions use LLM summarization, not entity type or relation keywords.

### R5. Crash-safe indexing and deletion

- Convert the document indexing and related API path to end-to-end async operation.
- A document update rebuilds the entire document as a new generation. Do not implement
  semantic incremental chunk updates in this task.
- Use document lease + monotonic fencing token + generation physical isolation + SQL CAS
  publication together. A stale worker may write invisible physical records but cannot
  publish them.
- State transitions include at least `PREPARING`, `VECTOR_WRITTEN`, `COMMITTED`,
  `GC_PENDING`, `GC_FAILED`, and `FAILED`.
- Build and validate SQL and Chroma data before switching SQL active pointers. Any failure
  leaves the old committed version queryable.
- Document deletion publishes a tombstone generation; it does not synchronously hard-delete
  current data across stores.
- Retain at least the two most recent committed physical versions and retain versions for at
  least 24 hours. GC may delete only after both retention constraints are satisfied.
- Batch reindex is explicit, user-authorized, per-document, resumable, and may partially
  succeed. Startup and normal queries must not silently incur model costs.

### R6. Recovery and GC

- FastAPI lifespan performs a bounded startup recovery scan before readiness and starts a
  cancellable async periodic recovery/GC task after startup.
- A database lease with fencing prevents multiple workers from acting as GC leader.
- GC jobs record retry count, next retry time, sanitized error, and state. Failures use
  exponential backoff and never modify an active pointer.
- Before delete, GC rechecks the current pointer, retention window, and rollback state.
  Deleting an already absent vector is success.
- Detect missing, damaged, or incompatible Chroma collections and mark
  `VECTOR_REBUILD_REQUIRED`. Rebuild only after an explicit authorized request.

### R7. Query extraction and retrieval

- Add `retrieval_mode=direct|entity|relation|mix`, defaulting to `mix`, independently from
  the existing `rag|agent` answer mode.
- Make one low-temperature keyword LLM call using JSON Schema to produce low- and high-level
  keyword groups.
- Parsing removes `<think>` blocks and an enclosing Markdown fence, tries `json.loads`, then
  one `json_repair` pass. Accept string lists or comma/semicolon/newline-delimited strings,
  ignore invalid items/extra fields, then normalize, preserve order, deduplicate, and limit.
- An empty/unknown object is not a valid cache entry. If both groups are unusable or the
  keyword LLM fails, degrade to direct chunk retrieval. If one group exists, use that route
  plus any other available route.
- Join each keyword group in order into one query string. Batch the low-level text,
  high-level text, and original question in one embedding request while keeping three
  independent embeddings.
- Use low-level embedding for entity search, high-level embedding for relation search, and
  the original question embedding for direct chunk search.
- Chroma performs coarse retrieval. SQL batch-validates active physical IDs and thresholds;
  stale candidates are discarded. Adaptively increase `n_results` until top-k is satisfied
  or a configured cap is reached, without recomputing query embeddings.
- Resolve entity/relation hits to complete source chunk IDs through SQL, then load active
  chunk text from SQL.
- In mix mode, interleave direct/entity/relation candidates round-robin and deduplicate by
  chunk ID. Preserve all retrieval paths, matched logical IDs, and route-specific scores.
  Do not add scores from different vector spaces.
- API accepts only final `similarity_top_k`. Per-route candidate top-k, oversampling, and
  thresholds are server configuration.

### R8. Reranking and context budget

- Rerank the fused candidates once. If the remote Cohere reranker fails, use an installed and
  enabled local reranker; otherwise continue with round-robin order and return explicit
  `reranker.status=unavailable`, `degraded=true`, and a sanitized reason.
- Default local fallback is `BAAI/bge-reranker-v2-m3`, stored under
  `.venv/models/bge-reranker-v2-m3`, configurable by environment.
- Device selection defaults to auto (CUDA then CPU) and supports an environment override.
- Normal queries never download a model. Download requires the feature flag, an explicit
  frontend confirmation, and an authenticated admin API call.
- Download only an allowlisted repository at a pinned revision, verify the manifest/files in
  a temporary directory, and publish atomically. Failure/cancellation cannot replace an
  installed model.
- Use an injectable tokenizer matching the answer model. The server owns an unbreakable max
  input budget; clients may request less. Apply entity/relation intermediate limits, allocate
  the remaining budget to chunks, then recount the complete prompt and hard-truncate again.
- Only chunks actually included in the final context may be returned as used sources.

### R9. API, frontend, security, and health

- Extend existing request/response schemas additively so old clients remain compatible.
- Add retrieval and reranker diagnostics without removing `status`, `answer`, or `sources`.
- Add frontend retrieval-mode controls, local-reranker consent/download/progress controls,
  reindex progress, and degraded-state presentation.
- Protect model download, batch reindex, manual recovery/GC, and detailed health endpoints
  with `ADMIN_API_TOKEN`. Frontend credentials remain in memory for the current session only.
- `/health/live` reports process liveness.
- `/health/ready` concurrently checks dependencies with short timeouts and exposes a sanitized
  summary. Required failures return 503/unready; optional failures return 200/degraded.
- `/health/detail` requires admin authentication and reports sanitized per-dependency status,
  latency, error code, last success, recovery backlog, and worker heartbeats. Never expose
  secrets, connection strings, raw document content, or stack traces.

### R10. Reference implementation fallback

- If implementation is blocked by an unclear algorithm, missing edge-case behavior, or an
  unexpected error, first inspect the corresponding code under
  `D:\Program Files\test\LightRAG\lightrag` before inventing new behavior.
- Treat LightRAG as evidence for behavior, not as a dependency or target architecture.
- Record the inspected LightRAG file/function and the adapted AnyRAG contract in task notes or
  code-review context when the reference materially influences an implementation decision.
- Keep the reference repository read-only. Do not import `lightrag`, copy whole functions or
  orchestration modules, assume its directory structure exists in AnyRAG, or bypass AnyRAG's
  project-owned SQL/vector/workflow abstractions.

## Acceptance Criteria

- [ ] Reindexing the same document is idempotent and does not duplicate graph rows, evidence,
      source mappings, or active vectors.
- [ ] The same normalized entity across chunks has one logical ID, merged provenance, one
      active aggregate vector, and deterministic description/type behavior.
- [ ] A-B and B-A have one undirected relation logical ID; keywords, descriptions, unique
      source weights, and complete source mappings merge correctly.
- [ ] Entity and relation queries return their active associated SQL chunks, and overlapping
      direct/entity/relation hits produce one chunk with all retrieval paths.
- [ ] A precomputed query embedding is used without another embedding call.
- [ ] Dimension mismatch, Chroma failure, SQL failure, extraction failure, and invalid schema
      produce traceable typed errors and do not publish partial generations.
- [ ] Failure injection at every generation transition preserves the old active version and
      startup recovery reaches a valid terminal state.
- [ ] Fencing/CAS prevents a stale worker from publishing after lease loss.
- [ ] Tombstone deletion immediately removes document evidence from query visibility and
      correctly recomputes or tombstones affected aggregates.
- [ ] GC never deletes active/rollback-protected versions, is idempotent, and retries failures
      without degrading active queries.
- [ ] Keyword failure degrades to direct retrieval; reranker failure uses local fallback when
      available or returns unreranked results with structured diagnostics.
- [ ] SQL remains the source of final chunk text even when Chroma holds a document copy.
- [ ] Health endpoints implement required/optional status semantics and redact secrets.
- [ ] Existing API clients that omit new fields continue to work.
- [ ] Default unit/integration tests run without network credentials using temporary SQLite,
      temporary Chroma, and deterministic model fakes.
- [ ] Explicit live smoke tests exist for configured real providers but do not run by default.
- [ ] Backend lint, type checking, tests, frontend lint/type checking/tests/build, migration
      validation, and structural recovery tests pass.
- [ ] Any behavior adapted from LightRAG is reimplemented behind AnyRAG-owned contracts, with
      no runtime import or modification of the reference repository.

## Out of Scope

- Directly importing or copying LightRAG implementation modules.
- Modifying any file under the LightRAG reference repository.
- LangGraph-based entity/relation storage.
- BM25 retrieval.
- A second vector database implementation.
- Guaranteed MySQL runtime/integration tests in this task.
- Full user authentication/RBAC or multi-workspace UI.
- Directed-relation schema, fuzzy alias resolution, or semantic incremental chunk updates.
- Automatic model downloads or automatic cost-incurring full reindex at startup/query time.

## Open Questions

None. Product and architecture decisions were resolved in the grill session on 2026-07-18.
