# AnyRAG Application Configuration Contract

**Status:** MVP implementation contract  
**Related:** [Embedding/storage](./embedding-storage-design.md), [LlamaIndex RAG](./llamaindex-rag-design.md), [FastAPI](./fastapi-api-design.md)

## 1. Single configuration boundary

Only `src/backend/composition.py` calls `load_dotenv()` and `os.getenv()`. It validates values once at FastAPI lifespan startup and returns immutable settings to factories. Routers, workflows, repositories, chunkers, and tests receive typed settings/dependencies; they never read `.env`.

```python
@dataclass(frozen=True)
class InvocationLogSettings:
    directory: Path

@dataclass(frozen=True)
class GraphSettings:
    aware_retrieval_enabled: bool
    related_chunk_selection: Literal["VECTOR", "WEIGHT"]
    entity_context_max_tokens: int
    relation_context_max_tokens: int

@dataclass(frozen=True)
class AppSettings:
    # Added composition contract: all runtime endpoints, models, secrets, and paths enter here.
    llm_base_url: str
    llm_api_key: str
    llm_model: str
    embedding_base_url: str
    embedding_api_key: str
    embedding_model: str
    embedding_batch_size: int
    chroma_persist_directory: Path
    sqlite_database_url: str
    rerank: RerankSettings
    invocation_log: InvocationLogSettings
    graph: GraphSettings
```

## 2. Required `.env` keys

| Key | Meaning | Validation |
| --- | --- | --- |
| `LLM_BASE_URL` | OpenAI-compatible chat-completions base URL | absolute HTTPS URL (or explicit local-dev exception) |
| `LLM_API_KEY` | secret for the LLM endpoint | non-empty; never log/return |
| `LLM_MODEL` | LLM model identifier | non-empty |
| `COHERE_API_KEY` | secret for Cohere reranking | non-empty; never log/return |
| `COHERE_RERANK_MODEL` | Cohere model selected by the deployment | non-empty; do not hard-code a paid-only model |
| `RERANK_CANDIDATE_TOP_K` | vector candidates sent to Cohere before final selection | integer from 1 to 50 |
| `EMBEDDING_BASE_URL` | OpenAI-compatible embeddings base URL; SiliconFlow is one value | absolute HTTPS URL (or local-dev exception) |
| `EMBEDDING_API_KEY` | embedding endpoint secret | non-empty; never log/return |
| `EMBEDDING_MODEL` | embedding model | exactly `BAAI/bge-m3` for MVP |
| `EMBEDDING_BATCH_SIZE` | texts per API request | positive integer; default `32` |
| `EMBEDDING_TOKENIZER_PATH` | preloaded local BGE-M3 `tokenizer.json` | non-blank local path; startup never downloads it |
| `CHUNK_MAX_TOKENS` | maximum real embedding tokens per chunk | integer `1..8192`; default `800` |
| `CHUNK_OVERLAP_TOKENS` | token overlap for oversized block windows | integer `0..CHUNK_MAX_TOKENS-1`; default `100` |
| `CHROMA_PERSIST_DIRECTORY` | local persistent Chroma location | non-empty relative/absolute writable path; never request input |
| `SQLITE_DATABASE_URL` | SQLite metadata database location | `sqlite:///...` URL only |
| `VECTOR_STORE_BACKEND` | runtime vector adapter | `chroma` or `qdrant`; default `chroma` |
| `QDRANT_URL` | optional migration/runtime endpoint | absolute HTTP(S) URL; required only for migration or Qdrant runtime |
| `QDRANT_API_KEY` | optional Qdrant secret | never log/return |
| `QDRANT_TIMEOUT_SECONDS` | Qdrant operation timeout | integer `1..300`; default `10` |
| `REDIS_CACHE_ENABLED` | enable parser and retrieval caches | boolean; default `false` |
| `REDIS_URL` | optional Redis endpoint | absolute `redis://` or `rediss://`; required when cache is enabled |
| `REDIS_SOCKET_TIMEOUT_SECONDS` | fail-open Redis timeout | integer `1..30`; default `2` |
| `REDIS_PARSER_TTL_SECONDS` | parser-result TTL | integer `60..2592000`; default `604800` |
| `REDIS_RETRIEVAL_TTL_SECONDS` | retrieval-candidate TTL | integer `1..86400`; default `300` |
| `REDIS_PARSER_MAX_ENTRY_BYTES` | parser-result entry cap | integer `1024..67108864`; default `8388608` |
| `REDIS_RETRIEVAL_MAX_ENTRY_BYTES` | retrieval-result entry cap | integer `1024..16777216`; default `2097152` |
| `INVOCATION_LOG_DIRECTORY` | local sensitive invocation JSON root | optional non-blank path; default `data/logs`; never request input |
| `LOCAL_RERANKER_ENABLED` | allow the local BAAI reranker in query fallback | boolean; default `false` |
| `LOCAL_RERANKER_MODEL_PATH` | local publication root containing `current.json` and immutable versions | local path; never request input |
| `LOCAL_RERANKER_MODEL_REPO` | installer allowlist identity | exactly `BAAI/bge-reranker-v2-m3` |
| `LOCAL_RERANKER_PINNED_REVISION` | immutable installer revision | exactly `953dc6f6f85a1b2dbfca4c34a2796e7dde08d41e` |
| `LOCAL_RERANKER_DOWNLOAD_ENABLED` | permit explicit admin installation | boolean; default `false` |
| `ADMIN_API_TOKEN` | admin-only health, recovery, GC, and model management | optional non-blank secret; never log/return |
| `GRAPH_AWARE_RETRIEVAL_ENABLED` | enable one-hop expansion and structured graph prompting | boolean; default `true`; `false` restores legacy graph-route mapping and Sources-only prompts |
| `UNIFIED_GOLDEN_PARITY_PASSED` | operator acknowledgement that the checked-in Markdown golden regression passed for the unified cutover | boolean; default `false`; required only while validating an upgrade migration job |
| `GRAPH_RELATED_CHUNK_SELECTION` | select graph-evidence chunks by restricted vector search or deterministic weighted polling | `VECTOR` or `WEIGHT`; default `VECTOR`; vector failures automatically use weighted fallback |
| `GRAPH_ENTITY_CONTEXT_MAX_TOKENS` | independent intermediate entity-context cap | integer from 1 to 10,799; default `2000` |
| `GRAPH_RELATION_CONTEXT_MAX_TOKENS` | independent intermediate relation-context cap | integer from 1 to 10,799; default `3000` |

The two graph context caps must sum to less than `10,800`, leaving room in the
12,000-token server input limit after the 1,200-token answer reservation.
Unused graph allowance flows to source chunks; clients cannot raise these
server-owned limits.

Qdrant and Redis settings are validated without connecting at settings-load
time. Chroma remains required as the default and as the source for migration.
Redis is a disposable fail-open cache; total capacity is controlled by the
deployment's bounded `maxmemory` and eviction policy, not by application-side
`CONFIG SET` calls.

`data/documents/` is intentionally absent: the Markdown source root is a fixed project contract, not deployment configuration. Chroma and SQLite paths are `.env` settings so different local/deployment volumes can be selected without source edits.

## 3. Safe example file

The checked-in [.env.example](../.env.example) shows keys and non-secret placeholders. `.env` is ignored by Git. Do not put actual keys in an example, test fixture, log, exception message, Chroma metadata, or SQLite row.

## 4. Failure contract

Missing/invalid values, invalid path scheme, unsupported embedding model, invalid
reranking configuration, or incompatible Chroma collection raise
`RagConfigurationError` during lifespan startup. The process serves no ready
API. Changing embedding model, returned vector dimension, or chunk policy
requires a new compatible Chroma collection and re-index. The direct chunk
collection name is derived from the complete policy identity, and graph startup
queues only indexed policy mismatches; configuration never silently reuses an
incompatible collection.

The local reranker installer is the only path permitted to publish the model
directory. It requires both feature/download switches, `ADMIN_API_TOKEN`, an
explicit confirmation, the allowlisted repository and the pinned revision. It
downloads into a sibling temporary directory, verifies the six-file SHA-256
manifest, moves the verified files into an immutable version directory, and
atomically replaces `current.json` to select that version. Failed publication
leaves the previous pointer unchanged, while cancellation stops the streamed
HTTPS download and removes only the current attempt's allowlisted temporary
files before returning its final status. A later request for the same verified
fixed revision returns the existing `ready` state without publishing another
version. Normal queries resolve the pointer, use `local_files_only=True`, and
never download.

## 5. Test boundary and deferred test design

Configuration unit tests pass a mapping or temporary settings object to the loader; they never load a developer `.env`. The full pytest fixture/matrix document is deliberately deferred until backend behavior has been implemented.
