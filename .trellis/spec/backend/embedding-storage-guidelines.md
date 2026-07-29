# Embedding and Persistent Storage Guidelines

Source of truth: [Embedding and persistent storage contract](../../../docs/embedding-storage-design.md).

## 1. Scope / Trigger

Read this before changing `embeddings/`, `vector_store/`, `persistence/`, or
the ingestion path that coordinates Chroma with SQLite. The MVP uses the
OpenAI-compatible protocol configured for SiliconFlow `BAAI/bge-m3`; it does
not contain vendor-specific SiliconFlow code.

## 2. Signatures

```python
# Added interfaces: isolate provider, vector-store, and SQLite concerns.
def build_embedding_client(settings: EmbeddingSettings) -> EmbeddingClient: ...
def build_chroma_document_store(*, identity: CollectionIdentity) -> ChromaDocumentStore: ...
def index_document(..., repository: IngestionRepository,
                   vector_store: ChromaDocumentStore, ...) -> IndexDocumentResult: ...
```

Routes pass DTOs to workflows only. Workflows use `delete_document` and the
LlamaIndex adapter; only `vector_store/` imports Chroma and only `embeddings/`
imports the OpenAI SDK.

## 3. Contracts

- `.env` names are `EMBEDDING_API_KEY`, `EMBEDDING_BASE_URL`,
  `EMBEDDING_MODEL=BAAI/bge-m3`, `EMBEDDING_BATCH_SIZE`, and
  `CHROMA_PERSIST_DIRECTORY`, and `SQLITE_DATABASE_URL`.
- BGE-M3 output is exactly 1024 finite floats per input. Validate count, order,
  and dimension before accepting vectors.
- Chroma persists locally at the configured directory in the versioned
  collection named by `CollectionIdentity`; SQLite is the current-state and
  attempt-record source of truth.
- A document no-op requires a prior `indexed` state plus the same content hash,
  chunk policy, collection, embedding model, and dimension.

## 4. Validation & Error Matrix

| Condition | Domain result |
| --- | --- |
| invalid embedding settings or non-1024D response | `EmbeddingConfigurationError` / `EmbeddingResponseError` |
| provider/network failure | `EmbeddingProviderUnavailableError` |
| collection metadata differs from identity | `CollectionCompatibilityError` |
| Chroma persistence/write/delete failure | typed `VectorStoreError` |
| duplicate active document ingestion | `DocumentBusyError` → API 409 |
| SQLite fault | `MetadataStoreError`; do not report indexing success |

## 5. Good / Base / Bad Cases

- Good: changed document → record attempt → delete vectors filtered by
  `document_id` → LlamaIndex write → mark SQLite `indexed`.
- Base: same fully compatible indexed state → record `unchanged`; do not call
  Chroma or embedding provider.
- Bad: after a partial failure, mark SQLite success or retain partial vectors.
  Mark a safe `failed` state and retry with deletion instead.

## 6. Tests Required

- Fake embedding tests prove order and 1024D validation without network.
- Collection tests prove metadata compatibility, stable chunk IDs, and
  document-filter deletion.
- Repository/workflow tests cover no-op, changed-to-empty, partial write,
  SQLite-finalization failure, retry, and same-document conflict.

## 7. Wrong vs Correct

### Wrong

```python
# Wrong: route code owns a provider client and writes opaque vectors directly.
collection.upsert(ids=[chunk_id], embeddings=[vector])
```

### Correct

```python
# Correct: workflow coordinates ports; Chroma writing stays behind its adapter.
vector_store.delete_document(document_id=document.document_id)
index.insert_nodes(nodes)
```

## Scenario: Optional Qdrant vectors and fail-open Redis caches

### 1. Scope / Trigger

Use this contract when changing the async vector-store port, Qdrant/Chroma
selection or migration, parser-result caching, retrieval-result caching, or the
SQLite transaction that publishes an active generation. Chroma remains a
dense-only v1 rollback/source adapter; the checked-in production example uses
local BGE-M3 with Qdrant v2.

### 2. Signatures

```python
class AsyncVectorStore(Protocol):
    identity: VectorCollectionIdentity
    async def upsert(records: Sequence[VectorRecord]) -> None: ...
    async def search(*, query_embedding, workspace_id, top_k): ...
    async def search_subset(*, query_embedding, workspace_id, record_ids, top_k): ...
    async def get_by_ids(*, record_ids, workspace_id): ...
    async def delete(*, record_ids, workspace_id) -> None: ...
    async def delete_physical_ids(physical_ids) -> None: ...

python -m backend.vector_store.migration [--kind all|chunk|entity|relation]
                                         [--batch-size N] [--dry-run]

workspaces.index_version INTEGER NOT NULL DEFAULT 0
AsyncGraphRepository.retrieval_cache_version() -> int
```

`ParserResultCache` wraps a synchronous byte-cache port because preparation is
synchronous. `RetrievalResultCache` wraps an async byte-cache port. Both use
versioned JSON codecs; pickle is forbidden.

### 3. Contracts

- `VECTOR_STORE_BACKEND` selects legacy `chroma` or explicit `qdrant`.
  `QDRANT_URL` is optional while Chroma runs, required for migration/Qdrant,
  and Qdrant client/server 1.18.x is required for the v2 profile.
- Keep one Qdrant collection per `chunk`/`entity`/`relation` vector kind and
  share it across workspaces. Collection metadata stores schema, vector kind,
  embedding protocol/model/dimension, and metric.
- Every point payload contains `workspace_id`, `logical_id`, `physical_id`, and
  `content`. The first two fields have keyword payload indexes. Every logical
  search/lookup/delete filter includes `workspace_id`.
- Qdrant point IDs cannot be arbitrary strings. Map the opaque project
  `physical_id` deterministically to UUIDv5 and keep the original physical ID
  in payload. Lookup must paginate and return every matching physical version;
  do not collapse results by logical ID.
- Compatible Chroma vectors may be copied in idempotent batches. Missing or
  mismatched model, dimension, metric, kind, or schema requires the source
  reindex/re-embedding path. `--dry-run` must not create collections/indexes or
  write points.
- Parser-cache keys contain workspace, stable source ID, content hash, parser
  ID/version, and cache schema. Parsed documents contain source-bound IDs and
  spans, so identical bytes at different locators must never share a value.
  Hits reuse parsed documents but always run the current chunker.
- Retrieval-cache keys contain workspace, normalized question, mode and
  effective settings, embedding/keyword model identities, cache schema, and
  authoritative `workspaces.index_version`. Final LLM answers are not cached.
- Retrieval results with `diagnostics.degraded=True` are not cached. The next
  request must retry transient keyword-model, vector-route, graph-expansion, or
  active-pointer failures instead of replaying degradation until TTL expiry.
- Successful generation/source-generation publication increments
  `index_version` in the same fenced SQL transaction that changes active
  visibility. Never rely on Redis key deletion for correctness; old keys age
  out by TTL.
- `REDIS_CACHE_ENABLED=false` is the default. Redis connection, timeout, and
  malformed-value failures are misses/no-ops. Enforce TTL and per-entry byte
  limits in code; bound total capacity with deployment `maxmemory` and an
  eviction policy, never application `CONFIG SET`.

### 4. Validation & Error Matrix

| Condition | Required result |
| --- | --- |
| Qdrant collection vector config/metadata/index differs | startup `VectorCollectionCompatibilityError`; serve no traffic |
| blank identity, non-finite/wrong-dimension vector | reject before adapter call |
| Qdrant transport/write/query failure | safe `AsyncVectorStoreError` with chained cause |
| incompatible or metadata-less Chroma source | migration refuses before target point writes; instruct source rebuild |
| Redis unavailable, timeout, corrupt JSON, wrong cache schema | cache miss/no-op; execute authoritative path |
| serialized cache entry exceeds configured cap | skip read/write; execute authoritative path |
| retrieval diagnostics are degraded | return the current result but skip cache write |
| failed/unpublished generation | do not advance workspace index version |
| committed update or tombstone | advance workspace index version exactly once in the publish transaction |

### 5. Good / Base / Bad Cases

- Good: validate/copy compatible Chroma vectors, verify counts, then explicitly
  change the runtime backend; v2 rollback restores the captured SQL baseline
  before applying the complete remote-v1 configuration.
- Base: Chroma + disabled Redis behaves exactly as the historical runtime and
  creates no Redis/Qdrant connections.
- Good: Redis is offline during deletion; SQLite still advances the workspace
  version, so recovered Redis cannot serve the old cached candidate key.
- Good: two source paths contain identical bytes; their stable source IDs select
  separate parser-cache entries and preserve document/span provenance.
- Bad: automatically switch backends, use a sentinel Qdrant metadata point,
  cache chunks/final answers, delete cache keys by scan, or dedupe Qdrant
  readback by logical ID. Also bad: cache a degraded mixed-retrieval result and
  extend a transient route outage for the retrieval TTL.

### 6. Tests Required

- Qdrant local-client tests: batch upsert/update, workspace and subset filters,
  multiple physical versions per logical ID, lookup, logical/physical delete,
  dimension checks, metadata compatibility, and builder index calls.
- Real local Chroma-to-Qdrant test: export embeddings/documents/payloads in
  multiple batches and verify physical IDs at the target.
- Migration tests: dry-run does not mutate, identity mismatch fails before
  reads/writes, empty batches stop safely, and repeat upsert is restart-safe.
- Cache tests: workspace/source/parser/model/parameter/version key isolation,
  identical-content source isolation, nested domain JSON round-trip, degraded
  result bypass, TTL/size bounds, corruption, and Redis fail-open.
- Migration-backed repository tests: failed publish leaves `index_version`
  unchanged; update and tombstone each increment once.
- Full Ruff, mypy, pytest, and Alembic `head -> previous -> head` round trip.

### 7. Wrong vs Correct

```python
# Wrong: Redis was down during delete, so this stale key may revive later.
await redis.delete(f"workspace:{workspace_id}:queries:*")

# Correct: visibility and invalidation share the authoritative SQL transaction.
source.active_source_generation_id = generation.source_generation_id
workspace.index_version += 1

# Wrong: a transient route failure remains readable until the cache TTL.
await retrieval_cache.put(result, **key_parts)  # result.diagnostics.degraded

# Correct: return degraded diagnostics, but let the next request retry.
if not result.diagnostics.degraded:
    await retrieval_cache.put(result, **key_parts)

# Wrong: arbitrary strings are not valid Qdrant point IDs.
PointStruct(id=record.physical_id, ...)

# Correct: stable UUID point ID plus lossless project identity in payload.
PointStruct(
    id=qdrant_point_id(record.physical_id),
    payload={"physical_id": record.physical_id, "workspace_id": record.workspace_id},
    ...,
)
```

## 8. Scenario: Explicit persistent-indexing implementation

### 1. Scope / Trigger

Use this convention when changing the configuration, Chroma adapter, SQLite
repository, or synchronous `index_document` flow. These layers share one
compatibility identity and must stay independently testable without a provider
request.

### 2. Signatures

```python
def load_settings(environment: Mapping[str, str] | None = None) -> AppSettings: ...
def build_chroma_store(*, embedding: EmbeddingSettings, storage: StorageSettings,
                       identity: CollectionIdentity) -> ChromaDocumentStore: ...
def index_document(*, document: MarkdownDocument, chunks: Sequence[MarkdownChunk],
                   identity: CollectionIdentity, repository: IngestionRepository,
                   vector_store: ChromaDocumentStore,
                   index: VectorStoreIndex) -> IndexDocumentResult: ...
```

Apply the schema with `alembic upgrade head`; `DocumentRepository.__init__`
must never call `create_all()` or otherwise mutate schema.

### 3. Contracts

- `load_settings` accepts a mapping for tests and only invokes `load_dotenv()`
  when no mapping is provided.
- `CollectionIdentity` contains protocol, model, dimension, and chunk policy;
  its metadata must equal the existing collection metadata exactly.
- Repository attempts retain an in-process document lock from `begin_attempt`
  through exactly one terminal call: `mark_unchanged`, `mark_indexed`, or
  `mark_failed`.

### 4. Validation & Error Matrix

| Condition | Required result |
| --- | --- |
| Non-HTTPS embedding endpoint, wrong model, invalid batch/SQLite URL | `RagConfigurationError` before dependencies are built |
| Missing/mismatched/non-finite 1024D response vector | `EmbeddingResponseError` |
| Existing collection metadata differs | `CollectionCompatibilityError` |
| Same document has an active local lease | `DocumentBusyError` |
| Chroma or LlamaIndex write fails | persist `failed` attempt with a safe exception-code string, then re-raise |

### 5. Good / Base / Bad Cases

- Good: changed content deletes vectors through `ChromaDocumentStore`, writes
  `TextNode`s through `VectorStoreIndex`, then marks SQLite indexed.
- Base: identical indexed content and identity records an `unchanged` attempt
  without accessing Chroma or an embedding provider.
- Bad: a workflow calls `collection.upsert()` directly, or a repository creates
  tables implicitly; both bypass durable boundaries and are forbidden.

### 6. Tests Required

- Settings tests pass a mapping, not the developer environment.
- Embedding tests assert count, finite values, and exactly 1024 dimensions.
- Workflow fakes assert delete → insert → metadata ordering, no-op behavior,
  failure recording, and busy-document behavior.
- Repository tests apply the Alembic revision to a temporary SQLite database,
  then prove failed work can retry.

### 7. Wrong vs Correct

```python
# Wrong: workflow owns a raw Chroma client and calls upsert itself.
chroma.collection.upsert(ids=ids, embeddings=vectors)

# Correct: workflow only coordinates its injected ports.
vector_store.delete_document(document_id=document.document_id)
index.insert_nodes(nodes)
```

## Scenario: Local BGE-M3 learned-sparse Qdrant v2 profile

### 1. Scope / Trigger

Use this contract when changing local embedding installation/runtime ownership,
Qdrant v2 schemas, learned-sparse indexing/retrieval, Dense/Sparse fusion, or
the non-destructive v1-to-v2 profile migration.

### 2. Signatures

```text
uv sync --extra local-embedding
PYTHONPATH=src python -m backend.embeddings.local_bge_m3 install
```

```python
AsyncEmbeddingRuntime.encode(texts, include_sparse) -> tuple[HybridEmbedding, ...]
QdrantVectorStore.count_workspace(workspace_id) -> int
QdrantVectorStore.delete_workspace(workspace_id) -> None
VectorProfileMigrationRepository.begin(...) -> VectorProfileMigrationSnapshot
VectorProfileMigrationRepository.commit(...) -> VectorProfileMigrationSnapshot
VectorProfileMigrationRepository.rollback(...) -> VectorProfileMigrationSnapshot
```

Chunk v2 uses named `dense` plus named `sparse`; Entity and Relation v2 use
only named `dense`. SQL tables `vector_profile_migrations` and normalized
source/document/pointer baseline tables own migration state and rollback data.

### 3. Contracts

- One FastAPI process owns one BGE-M3 model and one bounded inference queue for
  every workspace. `UVICORN_WORKERS` and local inference concurrency are `1`.
- The immutable model revision is installed below `.venv/models/bge-m3`.
  Runtime never downloads. Per-file downloads must match Content-Length, known
  sizes, and known SHA-256; short transfers retry at most three times.
- Production defaults to strict CUDA/FP16. Windows uses the official PyTorch
  CUDA 13.2 index; explicit CPU requires FP32 and never receives silent fallback.
- One model call returns aligned Dense plus learned Sparse output. Do not apply
  Qdrant BM25/IDF modifiers to BGE-M3 lexical weights.
- Qdrant client and server stay on compatible 1.18.x minor versions. Every
  operation and exact count filters `workspace_id`; point IDs remain stable
  UUIDv5 values derived from physical IDs.
- Qdrant Cosine collections normalize Dense vectors when they are stored.
  Publication readback therefore L2-normalizes the expected Dense vector before
  comparing components with `rel_tol=1e-6` and `abs_tol=1e-7`. Never compare a
  Qdrant Cosine readback directly with the raw near-unit BGE output; Sparse
  lexical weights are not normalized by this rule.
- Dense and Sparse result lists are independently SQL-active validated before
  weighted RRF. RRF remains inside logical `direct`, then existing route fusion
  and exactly one final rerank run.
- Dense-only and Sparse-only evaluation are explicit server retrieval methods.
  They return each method's independently validated top-k and do not post-filter
  an already RRF-truncated candidate DTO list.
- Profile rollback deletes only the current workspace from each target v2
  collection and verifies all three counts are zero before restoring SQL. The
  cleanup is idempotent so `ROLLING_BACK` can be retried after Qdrant failure.
- v1 collections remain unchanged. Local BGE-M3 accepts only Qdrant v2;
  OpenAI-compatible embedding accepts only v1 Qdrant/Chroma rollback profiles.

### 4. Validation & Error Matrix

| Condition | Required result |
| --- | --- |
| missing/corrupt model pointer or hash | startup/install typed local-model error; no publication |
| CUDA configured but unavailable | readiness/startup `local_embedding_cuda_unavailable`; no CPU fallback |
| wrong named vectors, revision, sparse modifier, or metadata | `VectorCollectionCompatibilityError`; serve no traffic |
| one direct Dense/Sparse query fails | healthy method continues with sanitized degradation and no cache write |
| both direct methods fail | typed retrieval failure, never `no_match` |
| raw BGE Dense norm is near one but Qdrant returns its Cosine-normalized value | normalize the expected Dense vector, then apply the bounded component tolerance; do not reject publication |
| Qdrant workspace count differs from SQL baseline | migration remains `VALIDATING`; commit is rejected |
| rollback target cleanup is incomplete | retain `ROLLING_BACK`; do not restore baseline pointers |
| local embedding paired with v1/Chroma or remote paired with v2 | `RagConfigurationError` before dependencies are built |

### 5. Good / Base / Bad Cases

- Good: one Chinese input returns 1024 finite Dense values and non-empty finite
  Sparse weights, then one Chunk point stores both representations.
- Good: a finite near-unit Dense vector such as norm `0.9999` survives Qdrant
  Cosine write/read normalization and still passes publication readback.
- Base: `HYBRID_SPARSE_ENABLED=false` retains local v2 Dense recall for diagnosis;
  a full rollback restores SQL baseline and restarts on remote v1.
- Good: rollback removes the target workspace's v2 physical points without
  changing another workspace in the shared collections.
- Bad: instantiate a model per workspace, add raw Dense/Sparse scores, enable
  Qdrant IDF, query stale points before SQL validation, or mutate v1 collections.

### 6. Tests Required

- Installer tests cover short-transfer retry, hashes, atomic publish,
  idempotency, corrupt existing versions, and path/reparse-point escape.
- Runtime tests cover strict CUDA/CPU, one encode call, ordering, queue bounds,
  invalid output, and a shared model instance across workspaces.
- Qdrant/indexing/retrieval tests cover exact v2 metadata, Chunk sparse
  readback, workspace isolation, counts, stale-pointer refill, weighted RRF,
  one-method degradation, isolated Dense/Sparse top-k, workspace cleanup,
  publication failure, and v1 compatibility.
- Migration tests prove reindex cancellation settles active publication, target
  counts are zero before baseline restoration, and `ROLLING_BACK` is retryable.
- The graph-indexing readback fake must simulate Qdrant Cosine normalization and
  include a near-unit vector regression; an exact echo fake alone is
  insufficient for this boundary.
- Run a real bounded CUDA Chinese Dense+Sparse smoke plus Ruff, mypy, offline
  pytest, and Qdrant client/server compatibility validation.

### 7. Wrong vs Correct

```python
# Wrong: stale Qdrant points contribute ranks and raw scores are mixed.
score = dense_hit.score + sparse_hit.score

# Correct: validate each list through SQL, then combine ranks only.
score = dense_weight / (rrf_k + dense_rank) + sparse_weight / (
    rrf_k + sparse_rank
)

# Wrong: Qdrant has normalized the stored vector, so raw equality reports a
# false publication mismatch for valid near-unit BGE output.
matches = all(isclose(actual, raw) for actual, raw in zip(readback, expected))

# Correct: compare the stored Cosine representation with the same expected
# representation under the owned tolerance.
norm = sqrt(fsum(value * value for value in expected))
normalized = tuple(value / norm for value in expected)
matches = all(
    isclose(actual, wanted, rel_tol=1e-6, abs_tol=1e-7)
    for actual, wanted in zip(readback, normalized, strict=True)
)
```
