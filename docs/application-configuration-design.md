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
    local_embedding: LocalEmbeddingSettings
    hybrid_retrieval: HybridRetrievalSettings
    chroma_persist_directory: Path
    sqlite_database_url: str
    rerank: RerankSettings
    invocation_log: InvocationLogSettings
    graph: GraphSettings
    auth: AuthSettings
```

## 2. Required `.env` keys

| Key | Meaning | Validation |
| --- | --- | --- |
| `EMBEDDING_BACKEND` | embedding/vector compatibility profile | `local_bge_m3` for Qdrant v2 or `openai_compatible` for v1 rollback |
| `LLM_BASE_URL` | OpenAI-compatible chat-completions base URL | absolute HTTPS URL (or explicit local-dev exception) |
| `LLM_API_KEY` | secret for the LLM endpoint | non-empty; never log/return |
| `LLM_MODEL` | LLM model identifier | non-empty |
| `VISION_ENABLED` | enable the isolated vision-LLM ingestion channel | boolean; default `false`; `false` keeps offline text-only PDF/DOCX behavior |
| `VISION_BASE_URL` | OpenAI-compatible vision endpoint base URL | required when `VISION_ENABLED=true`; absolute HTTPS URL; never shared with `LLM_BASE_URL` |
| `VISION_API_KEY` | vision endpoint secret | required when `VISION_ENABLED=true`; never log/return |
| `VISION_MODEL` | vision model identifier (any OpenAI-compatible provider, e.g. Grok) | required when `VISION_ENABLED=true`; non-empty |
| `VISION_TIMEOUT_SECONDS` | per-image vision call timeout | integer `1..600`; default `60` |
| `VISION_MAX_IMAGES_PER_SOURCE` | per-document image understanding budget | integer `1..5000`; default `50`; excess images are skipped with `VISION_IMAGE_SKIPPED` diagnostics |
| `VISION_MAX_IMAGE_BYTES` | per-image byte cap sent to the vision endpoint | integer `65536..33554432`; default `4194304` |
| `VISION_CONCURRENCY` | concurrent vision calls inside one Parser run | integer `1..16`; default `2` |
| `COHERE_API_KEY` | secret for Cohere reranking | non-empty; never log/return |
| `COHERE_RERANK_MODEL` | Cohere model selected by the deployment | non-empty; do not hard-code a paid-only model |
| `RERANK_CANDIDATE_TOP_K` | vector candidates sent to Cohere before final selection | integer from 1 to 50 |
| `EMBEDDING_BASE_URL` | v1 rollback OpenAI-compatible embeddings base URL | required only for `openai_compatible`; absolute HTTPS URL |
| `EMBEDDING_API_KEY` | v1 rollback embedding endpoint secret | required only for `openai_compatible`; never log/return |
| `EMBEDDING_MODEL` | embedding model | exactly `BAAI/bge-m3` for MVP |
| `EMBEDDING_BATCH_SIZE` | texts per API request | positive integer; default `32` |
| `LOCAL_EMBEDDING_MODEL_PATH` | verified local model publication root | non-blank path below project `.venv`; default `.venv/models/bge-m3` |
| `LOCAL_EMBEDDING_MODEL_REPO` | installer allowlist identity | exactly `BAAI/bge-m3` |
| `LOCAL_EMBEDDING_PINNED_REVISION` | immutable BGE-M3 model revision | exactly `5617a9f61b028005a4858fdac845db406aefb181` |
| `LOCAL_EMBEDDING_DEVICE` | strict local inference device | `cuda` (default) or explicit `cpu`; `auto` is rejected |
| `LOCAL_EMBEDDING_USE_FP16` | local inference precision | boolean; must be `false` on CPU |
| `LOCAL_EMBEDDING_BATCH_SIZE` | bounded texts per local model batch | integer `1..64`; default `8` |
| `LOCAL_EMBEDDING_MAX_CONCURRENCY` | process-wide inference concurrency | exactly `1` |
| `LOCAL_EMBEDDING_QUEUE_CAPACITY` | maximum queued local inference operations | integer `1..256`; default `8` |
| `EMBEDDING_TOKENIZER_PATH` | preloaded local BGE-M3 `tokenizer.json` | non-blank local path; startup never downloads it |
| `CHUNK_MAX_TOKENS` | maximum real embedding tokens per chunk | integer `1..8192`; default `800` |
| `CHUNK_OVERLAP_TOKENS` | token overlap for oversized block windows | integer `0..CHUNK_MAX_TOKENS-1`; default `100` |
| `CHROMA_PERSIST_DIRECTORY` | local persistent Chroma location | non-empty relative/absolute writable path; never request input |
| `SQLITE_DATABASE_URL` | SQLite metadata database location | `sqlite:///...` URL only |
| `VECTOR_STORE_BACKEND` | runtime vector adapter | `chroma` or `qdrant`; default `chroma` |
| `VECTOR_COLLECTION_PROFILE` | immutable vector schema family | `v2` with local BGE-M3/Qdrant, `v1` with remote rollback |
| `QDRANT_URL` | optional migration/runtime endpoint | absolute HTTP(S) URL; required only for Qdrant runtime; server must match client 1.18.x |
| `QDRANT_API_KEY` | optional Qdrant secret | never log/return |
| `QDRANT_TIMEOUT_SECONDS` | Qdrant operation timeout | integer `1..300`; default `10` |
| `HYBRID_SPARSE_ENABLED` | learned sparse direct recall | boolean; allowed only for `local_bge_m3` |
| `HYBRID_SPARSE_CANDIDATE_TOP_K` | learned sparse candidate window | integer `1..1000`; default `20` |
| `HYBRID_RRF_K` | direct Dense/Sparse reciprocal-rank constant | integer `1..10000`; default `60` |
| `HYBRID_DENSE_WEIGHT` | Dense RRF contribution | finite number `(0,100]`; default `1.0` |
| `HYBRID_SPARSE_WEIGHT` | learned sparse RRF contribution | finite number `(0,100]`; default `1.0` |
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
| `AUTH_ACCOUNTS` | static browser/API login accounts as comma-separated `username:password` entries | optional; plaintext or explicit `{bcrypt}` values; duplicate/malformed usernames fail startup |
| `TOKEN_SECRET` | HS256 JWT signing secret | required and non-blank when `AUTH_ACCOUNTS` is configured; never log/return |
| `AUTH_DEFAULT_ACCOUNT` | configured account that retains the base `WORKSPACE_ID` | optional; when set, must name an `AUTH_ACCOUNTS` entry |
| `WHITELIST_PATHS` | additional unauthenticated exact paths or explicit `/*` prefixes | optional; custom business routes run as guest against the base workspace |
| `GRAPH_AWARE_RETRIEVAL_ENABLED` | enable one-hop expansion and structured graph prompting | boolean; default `true`; `false` restores legacy graph-route mapping and Sources-only prompts |
| `UNIFIED_GOLDEN_PARITY_PASSED` | operator acknowledgement that the checked-in Markdown golden regression passed for the unified cutover | boolean; default `false`; required only while validating an upgrade migration job |
| `GRAPH_RELATED_CHUNK_SELECTION` | select graph-evidence chunks by restricted vector search or deterministic weighted polling | `VECTOR` or `WEIGHT`; default `VECTOR`; vector failures automatically use weighted fallback |
| `GRAPH_ENTITY_CONTEXT_MAX_TOKENS` | independent intermediate entity-context cap | integer from 1 to 10,799; default `2000` |
| `GRAPH_RELATION_CONTEXT_MAX_TOKENS` | independent intermediate relation-context cap | integer from 1 to 10,799; default `3000` |
| `UVICORN_WORKERS` | application process count while BGE-M3 is in-process | exactly `1` |

The two graph context caps must sum to less than `10,800`, leaving room in the
12,000-token server input limit after the 1,200-token answer reservation.
Unused graph allowance flows to source chunks; clients cannot raise these
server-owned limits.

Qdrant and Redis settings are validated without connecting at settings-load
time. The checked-in example selects local BGE-M3 plus Qdrant v2. Chroma remains
available only with the remote v1 rollback profile and as the source for migration.
Redis is a disposable fail-open cache; total capacity is controlled by the
deployment's bounded `maxmemory` and eviction policy, not by application-side
`CONFIG SET` calls.

Qdrant v2 cutover readiness is persisted in the SQL
`vector_profile_migrations` state machine. Startup validates the exact target
identity but never creates a rebuild or trusts an environment boolean. An
authorized `POST /api/admin/vector-profile/start` enters maintenance and starts
the full rebuild; commit requires a successful job, matching Chunk/Entity/
Relation counts, and explicit evaluation acknowledgement.

`data/documents/` is intentionally absent: the Markdown source root is a fixed project contract, not deployment configuration. Chroma and SQLite paths are `.env` settings so different local/deployment volumes can be selected without source edits.

When `AUTH_ACCOUNTS` is configured, each non-default username maps to a stable
opaque workspace ID and receives an immutable workspace-bound service graph.
`AUTH_DEFAULT_ACCOUNT` uses the configured base `WORKSPACE_ID` so existing data
does not need to move. Without accounts, the application remains in guest mode
on the base workspace. Account names never grant `ADMIN_API_TOKEN` privileges.

## 3. Safe example file

The checked-in [.env.example](../.env.example) shows keys and non-secret placeholders. `.env` is ignored by Git. Do not put actual keys in an example, test fixture, log, exception message, Chroma metadata, or SQLite row.

## 4. Failure contract

Missing/invalid values, invalid path scheme, unsupported embedding/profile combination, invalid
reranking configuration, or incompatible Chroma collection raise
`RagConfigurationError` during lifespan startup. The process serves no ready
API. Changing embedding model, returned vector dimension, or chunk policy
requires a new compatible Chroma collection and re-index. The direct chunk
collection name is derived from the complete policy identity, and graph startup
queues only indexed policy mismatches; configuration never silently reuses an
incompatible collection.

`local_bge_m3` is accepted only with `VECTOR_STORE_BACKEND=qdrant` and
`VECTOR_COLLECTION_PROFILE=v2`. `openai_compatible` is accepted only with v1;
Qdrant and Chroma are both valid v1 rollback stores. CPU+FP16, `auto` device,
model paths outside `.venv`, mutable/wrong revisions, learned sparse on the
remote backend, and worker counts other than one fail before traffic is served.

Malformed or duplicate `AUTH_ACCOUNTS`, missing `TOKEN_SECRET` with configured
accounts, an unknown `AUTH_DEFAULT_ACCOUNT`, and invalid whitelist syntax also
raise `RagConfigurationError` before the application serves traffic.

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
