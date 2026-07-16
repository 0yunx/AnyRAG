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
| `CHROMA_PERSIST_DIRECTORY` | local persistent Chroma location | non-empty relative/absolute writable path; never request input |
| `SQLITE_DATABASE_URL` | SQLite metadata database location | `sqlite:///...` URL only |
| `INVOCATION_LOG_DIRECTORY` | local sensitive invocation JSON root | optional non-blank path; default `data/logs`; never request input |

`data/documents/` is intentionally absent: the Markdown source root is a fixed project contract, not deployment configuration. Chroma and SQLite paths are `.env` settings so different local/deployment volumes can be selected without source edits.

## 3. Safe example file

The checked-in [.env.example](../.env.example) shows keys and non-secret placeholders. `.env` is ignored by Git. Do not put actual keys in an example, test fixture, log, exception message, Chroma metadata, or SQLite row.

## 4. Failure contract

Missing/invalid values, invalid path scheme, unsupported embedding model, invalid
reranking configuration, or incompatible Chroma collection raise
`RagConfigurationError` during lifespan startup. The process serves no ready
API. Changing embedding model, returned vector dimension, or chunk policy
requires a new compatible Chroma collection and re-index; configuration must
never silently reuse an incompatible collection.

## 5. Test boundary and deferred test design

Configuration unit tests pass a mapping or temporary settings object to the loader; they never load a developer `.env`. The full pytest fixture/matrix document is deliberately deferred until backend behavior has been implemented.
