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
