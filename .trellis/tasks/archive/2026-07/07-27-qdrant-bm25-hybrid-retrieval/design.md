# BGE-M3 Qdrant hybrid sparse retrieval design

## 1. Context

The current system uses a remote OpenAI-compatible `BAAI/bge-m3` endpoint to
produce 1024-dimensional dense vectors. Qdrant stores one unnamed dense vector
per Chunk, Entity, and Relation collection. SQLite owns active generations,
vector pointers, workspace isolation, publication fencing, migration state, and
retrieval-cache invalidation.

The target profile runs a pinned BGE-M3 model locally and uses one encoder pass
to produce dense and learned sparse representations. Chunk retrieval becomes a
dense+sparse hybrid; Entity and Relation remain dense-only. Traditional BM25,
Jieba, and Qdrant IDF modifiers are not part of the production design.

## 2. Selected architecture

```text
FastAPI lifespan (one process / one worker)
  |
  +-- SharedBgeM3Runtime (one model, one bounded inference queue)
  |     +-- encode_dense(texts)
  |     +-- encode_hybrid(texts) -> dense + learned sparse
  |
  +-- workspace A runtime
  +-- workspace B runtime
  +-- workspace N runtime

Indexing
  Chunk text --------> dense + sparse --> Qdrant Chunk v2
  Entity text -------\
  Relation text ------> dense ----------> Qdrant Entity/Relation v2

Query
  question ----------> dense + sparse
  dense hits --------> SQL active validation --\
  sparse hits -------> SQL active validation ---> direct RRF
  entity dense route ---------------------------> existing route fusion
  relation dense route -------------------------> existing route fusion
                                                  -> one final rerank
```

The remote OpenAI-compatible adapter remains available only in an explicit v1
rollback profile. It is not called by the default local profile.

## 3. Model installation and identity

### 3.1 Dependency and asset layout

Use an optional `local-embedding` project extra so normal offline tests do not
import heavyweight inference packages. The implementation task runs the extra
sync in the shared environment.

```text
.venv/
  Lib/site-packages/                  # torch, transformers, FlagEmbedding
  models/bge-m3/
    current.json                      # active immutable revision pointer
    versions/<revision>/              # Hugging Face snapshot
      config.json
      tokenizer.json / tokenizer files
      pytorch_model.bin
      sparse_linear.pt
      colbert_linear.pt
      install-manifest.json
```

The installer allowlists `BAAI/bge-m3` and one immutable Hugging Face revision.
It downloads to a staging directory, validates required files and recorded
hashes, atomically publishes the version directory, then atomically replaces
`current.json`. Re-running against a valid publication is a no-op. Query and
index code resolve only `current.json` and a local version directory; they never
pass a repository name to Transformers and never permit implicit downloads.

### 3.2 Runtime settings

Add one backend/profile boundary rather than independent switches that can form
invalid combinations.

```text
EMBEDDING_BACKEND=local_bge_m3|openai_compatible
LOCAL_EMBEDDING_MODEL_PATH=.venv/models/bge-m3
LOCAL_EMBEDDING_MODEL_REPO=BAAI/bge-m3
LOCAL_EMBEDDING_PINNED_REVISION=<immutable revision>
LOCAL_EMBEDDING_DEVICE=cuda|cpu
LOCAL_EMBEDDING_USE_FP16=true|false
LOCAL_EMBEDDING_BATCH_SIZE=<bounded positive integer>
LOCAL_EMBEDDING_MAX_CONCURRENCY=1
HYBRID_SPARSE_ENABLED=true|false
HYBRID_RRF_K=60
HYBRID_DENSE_WEIGHT=1.0
HYBRID_SPARSE_WEIGHT=1.0
```

`cuda` is the production default and fails startup/readiness if CUDA cannot be
used. `cpu` must be explicit and forces FP32. `auto` is not accepted. The model
identity includes repository, pinned revision, runtime protocol, dense
dimension, normalization, sparse protocol, and precision policy. Collection and
cache identities use that complete value, not only the model name.

The v1 rollback profile requires the old OpenAI-compatible endpoint, API key,
model, and v1 collection identities. Startup rejects mixed profiles.

## 4. Shared embedding runtime

Introduce project-owned values and ports independent of FlagEmbedding:

```python
@dataclass(frozen=True)
class SparseEmbedding:
    indices: tuple[int, ...]
    values: tuple[float, ...]

@dataclass(frozen=True)
class HybridEmbedding:
    dense: tuple[float, ...]
    sparse: SparseEmbedding | None

class AsyncEmbeddingRuntime(Protocol):
    identity: EmbeddingRuntimeIdentity
    async def encode(
        self, *, texts: Sequence[str], include_sparse: bool
    ) -> tuple[HybridEmbedding, ...]: ...
    async def ping(self) -> None: ...
    async def aclose(self) -> None: ...
```

`LocalBgeM3Runtime` imports FlagEmbedding lazily, loads the resolved local model
once, and serializes inference with an `asyncio.Semaphore(1)`. Blocking model
calls run through `asyncio.to_thread`. Long indexing inputs are split into
bounded batches and reassembled in input order. A text appears in only one model
call per indexing/query operation; sparse output for Entity/Relation may be
discarded when the combined batch is used.

Validation rejects blank inputs, output-count mismatch, non-1024D or non-finite
dense values, duplicate/negative sparse indices, non-finite/negative sparse
weights, and misaligned dense/sparse batches. Sparse indices are normalized to
sorted integers with matching values. BGE-M3 lexical weights are stored as
provided; Qdrant `Modifier.IDF` is not enabled.

The model runtime is created once in FastAPI lifespan before workspace graphs.
`build_chat_dependencies` and `build_graph_dependencies` receive the shared
runtime explicitly. Workspace shutdown never closes it. Lifespan closes all
workspace runtimes first, then the model. Configured multi-worker operation is
rejected; deployment documentation and the owned server entry point use one
worker.

The existing LlamaIndex bridge delegates dense requests to the same runtime so
there is no second model instance.

## 5. Qdrant v2 vector schema

### 5.1 Collection profiles

Create new physical collections. Existing v1 collections are neither altered
nor deleted.

```text
Chunk v2
  vectors_config:
    dense: size=1024, distance=Cosine
  sparse_vectors_config:
    sparse: SparseVectorParams(index=on_disk policy, modifier=None)

Entity v2 / Relation v2
  vectors_config:
    dense: size=1024, distance=Cosine
```

All collections retain keyword payload indexes for `workspace_id` and
`logical_id`. Immutable Qdrant metadata includes schema version, vector kind,
vector names, embedding protocol/model/revision, dense dimension/metric, sparse
protocol, and model-output normalization.

### 5.2 Project contracts

Extend `VectorCollectionIdentity` with an explicit vector profile rather than
inferring v1/v2 behavior from ad hoc names. Add optional sparse data to
`VectorRecord` without changing dense-only callers. Add an
`AsyncHybridVectorStore` protocol with sparse search methods; Qdrant v2
implements it, while Chroma and v1 adapters remain dense-only.

Dense v2 Qdrant queries specify `using="dense"`; sparse queries specify
`using="sparse"`. Upserts use one named-vector mapping for Chunk points and one
named dense mapping for Entity/Relation. Readback validation verifies the
expected named vectors and collection metadata exactly.

The stable Qdrant point ID continues to derive from `physical_id`. One Chunk
point contains both representations, so dense and sparse publication cannot
diverge at point identity level.

## 6. Indexing and publication

`graph_indexing._write_graph_vectors` calls the shared runtime once for the
ordered Chunk, Entity, and Relation texts. It creates Chunk records with dense
and sparse vectors and Entity/Relation records with dense vectors. Existing
source-generation manifests still contain one physical point per logical
record; no separate sparse pointer is introduced.

The publication order remains:

1. Stage source documents, blocks, Chunks, and diagnostics in SQLite.
2. Encode the ordered texts with the pinned local model.
3. Stage the vector manifest.
4. Upsert Chunk hybrid and Entity/Relation dense points to v2.
5. Flush and read back every physical point.
6. Atomically publish SQL pointers and source state.

Any model, sparse validation, Qdrant, readback, fencing, or cancellation failure
keeps the previous active generation visible and sends manifested v2 points to
the existing GC path. Collection identity stored on the source includes the
complete v2 model/vector profile.

## 7. Retrieval and fusion

### 7.1 Query encoding

`MixedRetriever` builds the same ordered route texts as today. The shared model
encodes them in one bounded call. Dense vectors feed direct/entity/relation.
Only the direct question's sparse output is used.

### 7.2 Active validation before RRF

Do not use Qdrant server-side RRF for the application result. Qdrant cannot know
the authoritative active SQL pointer, and stale physical points must not affect
rank contribution. Instead:

1. Run dense and sparse Chunk searches independently with workspace filters.
2. Refill each ranked list after SQL pointer validation using the existing
   bounded candidate-window behavior.
3. Apply deterministic weighted RRF to the validated lists:

```text
rrf(chunk) = dense_weight / (k + dense_rank)
           + sparse_weight / (k + sparse_rank)
```

4. Deduplicate by logical Chunk ID and retain dense/sparse ranks and raw scores.
5. Present the RRF-ordered candidates as the single logical `direct` route.
6. Apply the existing direct/entity/relation round-robin fusion.
7. Apply the existing one-pass Cohere/local-BGE reranker and context budget.

Equal weights and `k=60` are defaults; configuration and evaluation identity
record the effective values. Raw dense and sparse scores are never added.

If one Qdrant direct method fails, the healthy method continues and diagnostics
mark degradation. If query model inference fails, both direct methods fail; the
system does not silently call the rollback embedding backend. Explicit Entity
or Relation modes retain their current fail-closed behavior.

### 7.3 Diagnostics and cache

Keep `vector_recall` backward compatible for dense routes and add learned-sparse
recall diagnostics. Candidate diagnostics include method ranks, raw method
scores, RRF score, route ranks, pre/post-rerank movement, duplicate count, and
budget inclusion. Physical IDs, model paths, provider details, and raw errors
remain private.

Retrieval-cache keys include embedding backend/identity/revision, vector schema,
sparse enablement, candidate limits, RRF parameters, retrieval mode, and the
authoritative workspace `index_version`. Degraded results remain non-cacheable.

## 8. Maintenance, migration, cutover, and rollback

### 8.1 Persistent migration state

Extend the reindex state model with a versioned vector-profile migration record
and normalized baseline rows. The migration owns:

- workspace and job identity;
- from/to embedding and collection profiles;
- state (`PLANNED`, `MAINTENANCE`, `REBUILDING`, `VALIDATING`, `READY`,
  `COMMITTED`, `ROLLING_BACK`, `ROLLED_BACK`, `FAILED`);
- pre-cutover active document/source generations and relevant source metadata;
- the full active `vector_pointers` baseline;
- expected and actual Chunk/Entity/Relation counts;
- safe failure code and timestamps.

Baseline data lives in SQL tables, not a large JSON field. Capture maintenance
state and the baseline transactionally after active source/document leases have
drained. Maintenance state blocks RAG, Agent, document upload/delete, and other
index jobs. Authorized migration status, cancel, recovery, and rollback remain
available.

### 8.2 Explicit rebuild

Startup validates model and v2 collection compatibility but never creates a
full reindex job automatically. An authorized admin request creates the v2 job,
enters maintenance, captures the baseline, and starts/resumes the existing
bounded worker. v2 jobs use concurrency one by default because model inference
is globally serialized.

Per-source v2 publication may advance SQL generations while maintenance keeps
all read paths closed. Cutover becomes externally visible only when every source
has succeeded, manifests and pointers match, collection counts match, unresolved
failures are empty, and the evaluation/golden gate is acknowledged. The final
transaction marks the migration committed and advances the workspace cache
version; readiness then opens all v2 reads together.

### 8.3 Rollback

Before final acceptance, cancel/failure may restore the captured SQL source,
document, and pointer baseline in one fenced transaction and mark the migration
rolled back. Newly written v2 points remain isolated and are queued for GC; v1
collections are untouched. Reads stay closed until the operator switches the
configuration profile to `openai_compatible + v1` and restarts. Startup rejects
a backend/collection mismatch.

Because writes are blocked for the whole maintenance window, restoring the
baseline loses no concurrent document changes. Zero-downtime dual-write and
post-maintenance write reconciliation are out of scope.

## 9. API and frontend

Reuse the existing admin reindex surface but add explicit vector-profile action,
maintenance state, model/profile identity, per-kind counts, validation gates,
and rollback status. Add a dedicated rollback command guarded by the existing
admin authorization and explicit confirmation. Normal clients receive a stable
maintenance error while the gate is active.

The Operations UI shows model installation/readiness, migration phase, progress,
validation failures, and rollback availability. The Retrieval UI displays
dense/sparse recall paths and RRF diagnostics without exposing infrastructure
identifiers.

## 10. Compatibility matrix

| Embedding backend | Vector backend/profile | Supported behavior |
| --- | --- | --- |
| `local_bge_m3` | Qdrant v2 | default Dense+Sparse Chunk, dense graph routes |
| `openai_compatible` | Qdrant v1 | explicit rollback |
| `openai_compatible` | Chroma v1 | legacy rollback compatibility |
| `local_bge_m3` | Qdrant v1 | reject at startup |
| `openai_compatible` | Qdrant v2 | reject at startup |
| `local_bge_m3` | Chroma | reject for this task |

## 11. Important trade-offs

- Local inference removes remote embedding latency and enables one-model hybrid
  output, but adds a 2.27 GB asset, heavyweight dependencies, GPU ownership, and
  single-worker constraints.
- Application-side RRF transfers two candidate lists but preserves SQL-active
  rank correctness. Server-side RRF is rejected because stale points could
  affect fusion before authoritative filtering.
- Maintenance-mode migration has downtime but avoids dual-write and makes SQL
  rollback deterministic.
- Keeping the remote adapter and v1 collections increases temporary maintenance
  surface but provides a real rollback profile. Their deletion is a later task.

## 12. Evidence

- `FlagOpen/FlagEmbedding` official BGE-M3 documentation: one encode call can
  return `dense_vecs` and `lexical_weights`; the model is multilingual, 569M
  parameters, and approximately 2.27 GB.
- `qdrant/qdrant-client` 1.18.0 supports named dense vectors, sparse vectors,
  prefetch, and RRF query types.
- Local code evidence: `VectorCollectionIdentity` and `QdrantVectorStore`
  currently require one unnamed dense vector; `MixedRetriever` already owns
  route fusion and SQL-active refill; FastAPI currently builds dependencies per
  workspace; `ReindexCoordinator` already owns resumable SQL-backed jobs.
