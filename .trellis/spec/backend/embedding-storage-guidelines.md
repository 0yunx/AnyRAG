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
