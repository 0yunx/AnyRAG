# AnyRAG Embedding and Persistent Storage Interface Contract

**Status:** MVP implementation contract  
**Upstream consumers:** [Markdown ingestion](./markdown-ingestion-design.md), [LlamaIndex RAG](./llamaindex-rag-design.md)  
**MVP selection:** OpenAI-compatible Embeddings API, SiliconFlow configuration, `BAAI/bge-m3`, 1024-dimensional dense vectors

## 0. Fixed ownership and flow

```text
MarkdownChunk[]
  → embeddings/  (OpenAI-compatible API protocol only)
  → workflows/  (LlamaIndex TextNode / VectorStoreIndex orchestration)
  → vector_store/ (project port with Chroma default and optional Qdrant adapter)
  ↘ persistence/ (SQLite document + ingestion-attempt metadata)
```

| Owner | Owns | Must not own |
| --- | --- | --- |
| composition module | `.env` read, validated settings, concrete-object construction | routes, ingestion ordering |
| `embeddings/` | OpenAI-compatible request/response adapter and dimension validation | Chroma, SQLite, HTTP response |
| `vector_store/` | vector-store ports, Chroma/Qdrant adapters, collection compatibility, migration tooling | API keys, SQL, prompts |
| `persistence/` | SQLite schema and document/attempt repository | Chroma client, embedding HTTP calls |
| `workflows/` | unchanged check and ordered cross-store ingestion coordination | environment reads, raw provider/database clients |
| `api/` | DTO validation and typed-error → HTTP mapping | embedding, Chroma, SQLite construction |

Chroma is the default vector/retrieval-metadata store; Qdrant is an explicit
operator-selected alternative. SQLite is the source of truth
for document state and ingestion attempts. Neither store is transactionally
atomic with the other; the workflow records failure explicitly and makes every
retry clean up Chroma state first.

## 1. Constants, identities, and settings

```python
from dataclasses import dataclass
from pathlib import Path

# The suffix is a filesystem-safe digest of the complete chunk policy identity.
MVP_CHROMA_COLLECTION = "anyrag_markdown_bge_m3_<policy-digest>"
EMBEDDING_PROTOCOL = "openai-compatible-v1"
EMBEDDING_MODEL = "BAAI/bge-m3"
EMBEDDING_DIMENSION = 1024


@dataclass(frozen=True)
class EmbeddingSettings:
    # Values are assembled only by the composition module; API keys never leave it.
    api_key: str
    base_url: str
    model: str
    batch_size: int


@dataclass(frozen=True)
class SqliteSettings:
    # SQLite stays configurable because deployments may choose a writable volume.
    database_url: str


@dataclass(frozen=True)
class CollectionIdentity:
    # Changes to any field mean vectors are not compatible with this collection.
    name: str
    embedding_protocol: str
    embedding_model: str
    embedding_dimension: int
    chunking_policy_version: str
```

The composition module reads exactly these `.env` names:

```dotenv
# SiliconFlow is one OpenAI-compatible endpoint; no vendor-specific code is needed.
EMBEDDING_API_KEY=...
EMBEDDING_BASE_URL=https://api.siliconflow.cn/v1
EMBEDDING_MODEL=BAAI/bge-m3
EMBEDDING_BATCH_SIZE=32
CHROMA_PERSIST_DIRECTORY=data/chroma
SQLITE_DATABASE_URL=sqlite:///data/anyrag.sqlite3
```

`EMBEDDING_MODEL` must equal `BAAI/bge-m3` in the MVP. `EMBEDDING_BATCH_SIZE`
defaults to `32` and must be positive. The API key, base URL, or full provider
payload must never be logged, returned, or stored in Chroma/SQLite.

`CollectionIdentity` is stored as Chroma collection metadata and copied into
SQLite document records. Its collection name includes a deterministic digest
of the complete chunk policy. A model, dimension, or Markdown chunk-policy
change therefore opens a differently named collection and rebuilds documents
instead of mutating metadata or mixing vectors.

## 2. Embedding interface

**Owner:** `src/backend/embeddings/openai_compatible.py`.

```python
from typing import Protocol, Sequence


class EmbeddingError(Exception): ...
class EmbeddingConfigurationError(EmbeddingError): ...
class EmbeddingProviderUnavailableError(EmbeddingError): ...
class EmbeddingResponseError(EmbeddingError): ...


class EmbeddingClient(Protocol):
    # Added as the provider-neutral boundary used by workflows and test fakes.
    def embed_texts(self, *, texts: Sequence[str]) -> Sequence[Sequence[float]]:
        """Embed ordered non-blank texts; output position always matches input."""


def build_embedding_client(settings: EmbeddingSettings) -> EmbeddingClient:
    """Build the sole MVP OpenAI-compatible adapter from already validated settings."""


def validate_embedding_vectors(
    *, texts: Sequence[str], vectors: Sequence[Sequence[float]]
) -> None:
    """Reject mismatched order/count, empty vectors, non-finite values, or non-1024D output."""
```

| Input / outcome | Contract |
| --- | --- |
| `texts` | non-empty, ordered, non-blank cleaned `MarkdownChunk.text` values; caller batches at `batch_size`; this layer does not clean or re-tokenize |
| request | issue the OpenAI-compatible embeddings request with the configured `model` and input batch; no fallback model or endpoint |
| success | one finite 1024-dimensional vector per input, preserving input order |
| invalid startup settings | missing key/base URL, non-HTTPS base URL outside explicitly approved local development, other model, or non-positive batch size → `EmbeddingConfigurationError` |
| transport/rate-limit/provider 5xx | `EmbeddingProviderUnavailableError`; retryability is surfaced to the workflow |
| malformed/short/reordered/non-1024D response | `EmbeddingResponseError`; never silently truncate, pad, or write vectors |

The production adapter may use the official `openai` Python SDK with its
`base_url` setting, but no other package may import it. A fake implements
`EmbeddingClient` with deterministic 1024-dimensional vectors; default tests
must never call SiliconFlow or another paid endpoint.

### LlamaIndex bridge

`embeddings/` also owns the one bridge that adapts the same validated protocol
configuration to LlamaIndex's `BaseEmbedding` contract. It is passed explicitly
to `VectorStoreIndex`; workflows do not construct it and must not mutate global
`llama_index.core.Settings`.

```python
from llama_index.core.base.embeddings.base import BaseEmbedding


def build_llamaindex_embedding(
    settings: EmbeddingSettings,
) -> BaseEmbedding:
    # Added bridge: LlamaIndex gets the approved protocol/model without global state.
    """Return a 1024D BGE-M3 embedding adapter compatible with the project client."""
```

The first implementation must prove, in a no-network contract test, that the
bridge forwards model/base-URL configuration and rejects a dimension mismatch.

## 3. Persistent local Chroma interface

**Owner:** `src/backend/vector_store/chroma_store.py`.

```python
from typing import Protocol, Sequence

from llama_index.core.vector_stores.types import BasePydanticVectorStore


class VectorStoreError(Exception): ...
class CollectionCompatibilityError(VectorStoreError): ...
class VectorStoreUnavailableError(VectorStoreError): ...
class VectorWriteError(VectorStoreError): ...


class ChromaDocumentStore(Protocol):
    # Added for idempotent retry cleanup; this is the only direct Chroma mutation workflow needs.
    def delete_document(self, *, document_id: str) -> None:
        """Delete every vector whose safe metadata has this document_id; missing is a no-op."""

    def as_llamaindex_store(self) -> BasePydanticVectorStore:
        """Return the project-owned Chroma adapter used to build StorageContext."""


def build_chroma_document_store(
    *, identity: CollectionIdentity,
) -> ChromaDocumentStore:
    """Open data/chroma, create or validate one collection, then expose the narrow port."""
```

| Rule | Contract |
| --- | --- |
| client | `chromadb.PersistentClient(path=str(settings.chroma_persist_directory))`; create the directory only through this factory |
| collection | `get_or_create_collection(name=identity.name, metadata=...)`; metadata must exactly contain protocol, model, dimension, and chunk-policy version |
| existing collection | read its metadata before use; a missing/unequal required value raises `CollectionCompatibilityError`, never silently overwrites metadata |
| vector ID | always `MarkdownChunk.chunk_id`; LlamaIndex node ID is identical |
| Chroma document | exact `MarkdownChunk.text`; Chroma may store it for retrieval, but SQLite never duplicates full text |
| Chroma metadata | `document_id`, `chunk_index`, `source_path`, `content_hash`, `chunking_policy_version`, `token_count`, JSON `heading_path`, `start_offset`, and `end_offset`; values are scalar and safe to log |
| write | only `VectorStoreIndex.insert_nodes()` through the returned LlamaIndex adapter; routers and repositories never call raw `upsert` |
| deletion | direct collection deletion filters on `document_id`; it occurs before every non-no-op write attempt, including retry and changed-to-empty indexing |
| Chroma fault | connection, persistence, filter, or write failure becomes a typed `VectorStore...Error` with chained cause and safe IDs only |

The collection directory is runtime data selected by `CHROMA_PERSIST_DIRECTORY`; do not commit it or accept it from a request. `StorageContext.persist()` is forbidden; Chroma's configured persistent client is the only vector persistence path.

## 4. SQLite metadata interface

**Owner:** `src/backend/persistence/ingestion_repository.py`. Use a migration
tool chosen with the first implementation; application startup must not create
or alter tables ad hoc.

### 4.1 Logical schema

| Table | Key columns | Purpose |
| --- | --- | --- |
| `documents` | `document_id` PK, `source_path` unique, `current_content_hash`, `chunking_policy_version`, `collection_name`, `embedding_model`, `embedding_dimension`, `chunk_count`, `status`, `last_error_code`, `updated_at` | current known state for one stable source path |
| `ingestion_attempts` | `attempt_id` PK, `document_id` FK, `requested_content_hash`, `chunking_policy_version`, `collection_name`, `status`, `chunk_count`, `error_code`, `started_at`, `finished_at` | immutable audit of each synchronous request |

`status` is one of `indexing`, `indexed`, or `failed` in `documents`; attempts
use `started`, `unchanged`, `indexed`, or `failed`. Timestamps are UTC with
explicit timezone semantics. SQLite stores safe path and IDs, never API keys,
raw Markdown, embeddings, prompts, or provider payloads.

```python
from dataclasses import dataclass
from typing import Literal, Protocol


@dataclass(frozen=True)
class IndexState:
    # Added snapshot: determines whether a request is a safe no-op before Chroma mutates.
    document_id: str
    content_hash: str | None
    chunking_policy_version: str | None
    collection_name: str | None
    embedding_model: str | None
    embedding_dimension: int | None
    status: Literal["indexing", "indexed", "failed"] | None


class DocumentBusyError(Exception): ...
class MetadataStoreError(Exception): ...


class IngestionRepository(Protocol):
    # Added coordination port: SQLite is the durable state record, not a route concern.
    def begin_attempt(self, *, document_id: str, source_path: str, content_hash: str,
                      identity: CollectionIdentity) -> tuple[str, IndexState]: ...
    def mark_unchanged(self, *, attempt_id: str) -> None: ...
    def mark_indexed(self, *, attempt_id: str, chunk_count: int) -> None: ...
    def mark_failed(self, *, attempt_id: str, error_code: str) -> None: ...
```

`begin_attempt` acquires a document-scoped SQLite lease within a short
transaction and records a `started` attempt. A concurrent request for the same
`document_id` raises `DocumentBusyError`; it maps to the existing `409` API
contract. No lease spans an HTTP API call longer than necessary without a
document-keyed coordination mechanism; the first implementation must make that
mechanism explicit and test it.

## 5. Ingestion coordination interface

**Owner:** `src/backend/workflows/index_document.py`.

```python
def index_document(
    *,
    document: MarkdownDocument,
    chunks: Sequence[MarkdownChunk],
    identity: CollectionIdentity,
    repository: IngestionRepository,
    vector_store: ChromaDocumentStore,
    index: VectorStoreIndex,
) -> IndexDocumentResult:
    # Added orchestration: makes unavoidable SQLite/Chroma partial states explicit and retryable.
    """Synchronously return indexed/unchanged or raise a typed domain error."""
```

| Step | Required behavior |
| --- | --- |
| 1. begin | call `begin_attempt`; fail fast on a duplicate in-progress document |
| 2. no-op | only if prior state is `indexed` and content hash, chunk-policy version, collection name, model, and dimension all equal `identity`; mark attempt `unchanged`, perform no Chroma or embedding write |
| 3. clean old state | for every other outcome, `delete_document(document_id)` before creating/inserting nodes; missing vectors are not an error |
| 4. write | map chunks through the existing LlamaIndex node mapper and call `index.insert_nodes(nodes)`; empty chunks deliberately write no nodes |
| 5. commit success | after Chroma reports success, atomically mark the attempt and document `indexed` with the new chunk count |
| 6. fail | on Chroma, embedding, LlamaIndex, or SQLite-finalization failure, record safe typed error code as `failed` when SQLite is available, then re-raise; never report success |
| 7. retry | retry repeats steps 1–5, including deletion. This removes partial nodes left by a prior write failure; there is no old-version rollback |

If Chroma succeeds but final SQLite success recording fails, the request fails
and the next retry deletes/re-writes those same stable chunk IDs. If deletion
succeeds and writing fails, the old vectors are intentionally absent until
retry. These are accepted MVP trade-offs, not hidden atomicity claims.

## 6. Required tests and forbidden dependencies

| Test area | Required assertion |
| --- | --- |
| settings | SiliconFlow-style base URL/key is accepted without vendor branching; missing/unsafe/invalid settings fail safely |
| embedding | ordered batches, 1024D validation, malformed response, provider unavailable, fake-only default test suite |
| collection | persistent path, initial metadata, exact compatibility comparison, stable IDs/metadata, document-filter delete, incompatible model/dimension/policy rejection |
| repository | migration-backed schema, state transitions, safe metadata only, same-document conflict, independent documents can proceed |
| workflow | matching indexed state is a no-op; changed content/policy/model deletes then writes; changed-to-empty succeeds with zero chunks; partial write and SQLite-finalization failures become retryable `failed` states |
| boundary | no route/workflow direct `chromadb` or `openai` import; no global LlamaIndex `Settings`; no production network from unit tests |

Forbidden in this MVP: provider-specific SiliconFlow code, a second embedding
model, automatic model fallback, remote Chroma server settings, raw concrete
vector-client access from routes/workflows, embedding/vector storage in SQLite,
implicit collection metadata migration, MySQL, and LangExtract. Qdrant and
Redis are optional adapters; neither is required by the default runtime.

## 7. Future boundaries

| Future change | Required new design work |
| --- | --- |
| another OpenAI-compatible model | collection naming/rollout, dimension validation, re-index migration |
| Jina/BGE local adapter | explicit provider adapter and collection compatibility decision |
| Qdrant deployment | run compatible-copy validation/migration, verify counts, then explicitly select the adapter |
| MySQL | repository/migration dialect review; preserve repository protocol |
| atomic replacement | versioned collections or write-then-switch pointer protocol |
