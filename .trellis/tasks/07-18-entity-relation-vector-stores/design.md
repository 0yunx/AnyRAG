# Design: Entity and Relation Vector Stores

## Architectural Boundaries

The implementation extends existing AnyRAG boundaries instead of adopting LightRAG's
directory structure:

1. Composition constructs async SQL repositories, model clients, vector adapters, recovery,
   GC, indexing, and query workflows.
2. SQL is the source of truth for visible versions and source text.
3. Chroma is a derived similarity index behind a project-owned async protocol.
4. Workflow modules own ordering, state transitions, fallback, and error mapping.
5. FastAPI and React expose additive request, response, admin, and status controls.

The existing LlamaIndex adapter may remain at a narrow compatibility boundary, but workflow
contracts must not expose raw Chroma or require global LlamaIndex settings.

## Reference Implementation Policy

`D:\Program Files\test\LightRAG\lightrag` is the primary read-only behavioral reference when
the target code and task artifacts do not fully determine an implementation detail or when a
failure requires comparison with the source design. Use it to trace invariants, ordering,
merge semantics, query fallback, and diagnostic behavior. Translate the observed behavior into
AnyRAG-owned DTOs, repositories, vector protocols, and workflows.

Reference use must remain surgical. Capture the relevant file/function and the behavior being
adapted, but do not modify the LightRAG repository, import it at runtime, copy entire functions
or modules, or reproduce its directory architecture. Any conflict is resolved in favor of this
task's PRD, AnyRAG's Trellis specs, and AnyRAG's existing contracts.

## Identity Model

### Workspace

Every logical key is scoped by `workspace_id`. SQL uses composite unique constraints. Shared
Chroma collections require an explicit workspace equality filter on every operation.

### Chunks

- `document_id` remains stable for a source path.
- Each full document update creates a `generation_id` and fencing token.
- Logical chunk provenance is stored in SQL; the Chroma physical record includes generation.
- SQL active document generation determines whether a chunk is visible.

### Entities

1. Normalize display input with NFKC and collapsed whitespace.
2. Casefold the identity key.
3. Compute stable logical ID `ent-{hash(identity_key)}`.
4. Use physical Chroma ID `{workspace}:ent-{hash}:{aggregate_revision}`.
5. SQL entity vector pointer selects the only visible physical revision.

### Relations

1. Normalize both entity keys.
2. Sort the endpoint pair.
3. Compute stable logical ID from the canonical pair.
4. Use a revisioned physical Chroma ID and SQL active pointer as for entities.

## SQL Model

Exact names may follow project conventions, but the schema must represent these concepts:

- `workspaces` or an implicit default workspace key.
- `documents`: stable document identity and active/tombstone generation pointer.
- `document_generations`: generation state, fencing token, content/chunking identity,
  attempt metadata, error code, timestamps, and publish/rollback fields.
- `chunks`: versioned authoritative chunk text and provenance.
- `entities`: stable logical entity identity and current aggregate fields.
- `entity_chunks`: version-aware evidence/source association with unique constraints.
- `relations`: canonical endpoints and current aggregate fields.
- `relation_chunks`: version-aware evidence/source association, description, keywords, and
  weight contribution with unique constraints.
- `vector_pointers`: or type-specific pointer fields mapping logical records to active
  physical IDs and aggregate revisions.
- `extraction_cache`: content-addressed validated extraction payload and version keys.
- `document_leases`: owner, monotonic fencing token, expiry, and renewal timestamp.
- `gc_leases`: single-leader lease for recovery/GC.
- `gc_jobs`: physical/logical ID, vector kind, state, retry/backoff, retention, and error.
- `background_worker_status`: heartbeat/last-success data used by detailed health checks.
- `reindex_jobs` and job items: resumable per-document progress and diagnostic outcomes.

Use foreign keys and unique constraints rather than JSON arrays for authoritative source
mappings. Store enum-like states as portable strings with application validation unless a
project spec requires a database enum. Alembic owns schema creation and upgrades.

## Publication Protocol

For one document generation:

1. Acquire or renew the document lease and obtain a new fencing token.
2. Insert `PREPARING` generation using SQL CAS.
3. Split the full document and store versioned authoritative chunks.
4. Extract entity/relation evidence with bounded concurrency and cache reuse.
5. Validate all evidence, then derive the affected graph aggregates deterministically.
6. Write versioned chunk/entity/relation physical records to Chroma.
7. Read back and validate IDs, dimensions, workspace, revision, and record counts.
8. CAS generation from `PREPARING` to `VECTOR_WRITTEN` using the fencing token.
9. In one SQL transaction, switch document and affected aggregate pointers, create GC jobs
   for superseded physical records, and mark `COMMITTED`.
10. Release the lease. GC is independent of publication success.

A worker that loses its lease can continue writing only isolated physical IDs. Every SQL
state mutation and pointer publication includes the expected state and fencing token, so a
stale worker cannot publish.

Deletion follows the same protocol with a tombstone generation. Removed evidence is excluded
from aggregate derivation; affected entity/relation pointers switch to recomputed revisions or
null tombstones.

## Recovery State Machine

- `PREPARING`: inspect whether the owner lease is current. If abandoned, validate recoverable
  SQL/Chroma artifacts; either resume toward `VECTOR_WRITTEN` or mark `FAILED` and queue
  physical cleanup.
- `VECTOR_WRITTEN`: verify all expected records. Publish only through the original fenced CAS;
  otherwise fail and queue cleanup.
- `COMMITTED`: active SQL pointers are authoritative. Ensure superseded records have GC jobs.
- `GC_PENDING`: eligible only after two-version and 24-hour retention constraints.
- `GC_FAILED`: retry according to `next_retry_at`; active data remains untouched.
- `FAILED`: never query-visible; retain diagnostic state and clean isolated physical records.

Startup performs a bounded quick scan before readiness. Deep validation and cleanup run in a
cancellable periodic task under the GC lease. Shutdown cancels and awaits the task cleanly.

## Vector Protocol and Chroma Adapter

The project protocol is async and operates on project DTOs. Chroma's synchronous work runs in
a controlled thread boundary. Required operations include upsert, precomputed-vector search,
get, delete, and flush/commit semantics.

Collections are shared by workspace but separated by vector kind. Each identity contains:

- collection schema version;
- embedding protocol/model/dimension;
- cosine metric;
- vector kind;
- content/prompt policy versions where relevant.

Search uses workspace filtering and returns physical IDs. The workflow maps them to logical
records and SQL-validates the active pointers. Adaptive oversampling prevents stale retained
revisions from consuming final top-k. GC bounds the stale population.

## Extraction and Aggregation

The extractor returns validated entity and relation DTOs for one chunk. A relation endpoint
must resolve to an extracted entity identity. Aggregation reads active evidence rather than
mutating an opaque JSON list, enabling idempotency and document deletion.

Description combination is deterministic before optional LLM summarization. Cache keys and
aggregate revision inputs include every model, prompt, schema, and summary policy version that
can change output. The aggregate content used for embeddings is:

- entity: `{display_name}\n{description}`;
- relation: `{keywords}\t{canonical_source}\n{canonical_target}\n{description}`.

Entity type majority ties must use a documented deterministic tiebreaker. Keyword union and
description fragment order must be stable regardless of async task completion order.

## Query Flow

1. Validate request, workspace, retrieval mode, final top-k, and client-requested budget.
2. For non-direct modes, call the keyword LLM once and parse with finite tolerance followed by
   normalized typed values.
3. Batch embed up to three independent texts: original question, joined low-level keywords,
   and joined high-level keywords.
4. Search the requested vector routes using independent candidate limits and thresholds.
5. SQL-validates active physical pointers and loads current graph/source mappings.
6. Entity and relation hits resolve to logical chunk IDs; relation chunks exclude already
   selected entity chunks where required by the route policy.
7. SQL validates active chunk generation and loads authoritative text.
8. Mix mode round-robins direct/entity/relation candidates and deduplicates chunk IDs while
   merging provenance diagnostics.
9. Apply remote rerank, local fallback, or explicit unreranked order.
10. Apply final top-k and staged token budgets, assemble the prompt, recount, and hard-truncate.
11. Synthesize the answer and return only sources actually included in the final prompt.

Keyword failure degrades to direct-only retrieval. A missing entity or relation index degrades
mix mode when direct retrieval remains healthy; explicit entity/relation mode returns a typed
unavailable error.

## Reranker Fallback and Download

Remote Cohere is preferred. A locally installed, enabled `BAAI/bge-reranker-v2-m3` is the
second choice. If neither works, the response remains usable with round-robin order and a
structured degraded reranker status.

Local model download is a separate authenticated admin workflow. The server feature flag and
explicit user confirmation are both required. Download uses an allowlist, pinned revision,
temporary directory, manifest/file validation, cancellation, progress reporting, and atomic
publication under `.venv/models`. The installed-state check verifies files, not only SQL.

## API and Operations

Request changes are additive: `retrieval_mode` defaults to `mix`, and any client budget can
only reduce the server maximum. Response changes add route provenance, reranker status,
degradation reasons, and safe diagnostics while retaining existing answer/source fields.

Admin-token endpoints own model download, explicit rebuild, manual recovery/GC, and detailed
health. Public readiness returns only safe dependency summaries. Detailed health never exposes
credentials, URLs with secrets, raw exceptions, document content, or model responses.

## Compatibility and Migration

- Preserve the old Chroma collection unchanged. Create new explicit-cosine collections.
- Mark existing indexed documents `reindex_required` for the new collection schema.
- Reindex is explicit and per-document; no automatic provider calls at startup.
- Keep old API clients functional through defaults and additive fields.
- Maintain SQLite as the tested database. Avoid SQLite-only ORM field types and constraints
  where a portable SQLAlchemy equivalent exists.
- LightRAG remains a read-only reference only.

## Key Trade-offs

- Versioned physical IDs increase retained Chroma records, but make pre-publication writes and
  rollback safe. Adaptive SQL validation plus delayed GC addresses query pollution.
- SQL duplicates chunk text already carried by Chroma, but enables authoritative provenance,
  consistent final context, and complete Chroma rebuild.
- Full-document generation rebuild is more expensive than incremental chunk reuse, but keeps
  evidence deletion and publication semantics provable. Extraction caching limits repeated
  LLM cost without changing consistency.
