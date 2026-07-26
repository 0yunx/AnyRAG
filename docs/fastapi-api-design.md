# AnyRAG FastAPI MVP Interface Contract

**Status:** MVP implementation contract  
**Workflow contracts:** [Markdown ingestion](./markdown-ingestion-design.md), [Embedding and storage](./embedding-storage-design.md), [LlamaIndex RAG](./llamaindex-rag-design.md)

## 0. Fixed HTTP surface

| Method | Path | Purpose | Success |
| --- | --- | --- | --- |
| `GET` | `/health` | confirm local dependency construction | `200` |
| `POST` | `/documents/index` | synchronously index one filename in `data/documents/` | `200` |
| `POST` | `/rag/ask` | produce a non-streaming RAG answer with safe sources | `200` |
| `POST` | `/agent/chat` | run the stateless LangChain Agent with the single typed RAG tool | `200` |

The local console adds explicit document-library and maintenance routes under `/api`. Arbitrary paths, streaming/SSE, general authentication, pagination, multi-agent orchestration, arbitrary Agent tools, and CORS-policy endpoints remain out of scope. The API never exposes embeddings, vector/database clients, LlamaIndex objects, `.env` values, or absolute paths.

## 1. Application construction and injection

**Owner:** `src/backend/api/app.py`, `src/backend/api/dependencies.py`.

```python
from dataclasses import dataclass
from fastapi import Depends, FastAPI, Request


@dataclass(frozen=True)
class AppServices:
    # Added application container: routes receive workflows, never infrastructure clients.
    index_document: IndexDocumentWorkflow
    answer_rag: AnswerRagWorkflow
    rerank_candidate_top_k: int


def create_app() -> FastAPI:
    """Build the app, handlers, middleware, and one lifespan constructor."""


def get_services(request: Request) -> AppServices:
    """Return initialized application services; do not construct per request."""
```

The lifespan validates settings and builds the OpenAI-compatible embedding bridge, persistent Chroma store, SQLite repository, LlamaIndex index, and workflows before serving. It stores only `AppServices` in `app.state`. Configuration/collection incompatibility prevents startup; a half-built app must not report ready. Routes must not call `os.getenv`, `chromadb`, `openai`, SQLite, or `llama_index`.

## 2. Common DTOs and headers

```python
from typing import Literal
from pydantic import BaseModel, Field


class ApiError(BaseModel):
    # Added stable error envelope: details stay in logs, not client responses.
    code: str
    message: str


class ErrorResponse(BaseModel):
    error: ApiError


class HealthResponse(BaseModel):
    status: Literal["ok"]


class SourceCitation(BaseModel):
    document_id: str
    chunk_id: str
    source_path: str  # Always relative to data/documents, never an OS path.
    score: float | None
    excerpt: str = Field(max_length=500)
```

Every response has `X-Request-ID`. Middleware generates an opaque UUID when absent; a supplied value is accepted only when it is a short validated token. No response contains stack traces, raw provider/database errors, credentials, absolute paths, unbounded chunks, or prompts.

## 3. Health route

```python
@router.get("/health", response_model=HealthResponse)
async def get_health() -> HealthResponse:
    # Added readiness endpoint: success proves lifespan completed local construction.
    return HealthResponse(status="ok")
```

It does not read files, call an embedding provider, execute a vector query, or mutate stores. External provider availability is a request-time `503`, not a paid-network health check.

## 4. Document indexing route

```python
class IndexDocumentRequest(BaseModel):
    # HTTP validation is preliminary; the fixed-directory loader remains authoritative.
    file_name: str = Field(min_length=1, max_length=255)


class IndexDocumentResponse(BaseModel):
    document_id: str
    content_hash: str
    status: Literal["indexed", "unchanged"]
    chunk_count: int = Field(ge=0)


@router.post("/documents/index", response_model=IndexDocumentResponse)
async def index_document_route(
    request_body: IndexDocumentRequest,
    services: AppServices = Depends(get_services),
) -> IndexDocumentResponse:
    """Synchronously delegate one fixed-directory filename to the ingestion workflow."""
```

`file_name` is required. The loader rejects separators, absolute/traversal forms, directory/symlink escape, non-Markdown extension, missing files, and invalid UTF-8. `indexed` returns after successful delete-then-write; `unchanged` makes no embedding/vector write. An empty or heading-only changed document is valid with `chunk_count: 0`. The handler accepts no bytes or raw filesystem path and returns no chunk text.

## 4.1 Local document library

`GET/POST /api/documents`, `GET/DELETE /api/documents/{document_id}`, and
`POST /api/documents/{document_id}/index` expose the local single-file library.
Upload keeps the raw-body contract with `X-File-Name` and requires the canonical
media type for the allowlisted extension:

| Extension | Content-Type | Limit |
| --- | --- | --- |
| `.md` | `text/markdown` | 2 MiB |
| `.pdf` | `application/pdf` | 50 MiB, 500 pages, 20 MiB extracted text |
| `.csv` | `text/csv` | 20 MiB, 100,000 rows, 256 columns, 64 KiB per cell |

Unsupported extensions, extension/media mismatches, and resource limits return
`UNSUPPORTED_DOCUMENT_TYPE`, `DOCUMENT_MEDIA_MISMATCH`, and
`SOURCE_LIMIT_EXCEEDED` before storage. Known CSV/PDF parse failures use stable
422 codes such as `CSV_HEADER_INVALID`, `INVALID_PDF`,
`PDF_PASSWORD_REQUIRED`, `OCR_REQUIRED`, `EMPTY_DOCUMENT`, and
`SOURCE_LIMIT_EXCEEDED`. Parser errors never expose paths, source text, cells,
or third-party metadata.

Document summaries add `media_type` and `has_warnings`. Details add ordered
active-generation `diagnostics` plus typed page/row provenance on chunks.
Retrieval diagnostics also return each candidate's ordered persisted `spans`.
Diagnostics become visible only when their source generation commits; an
unpublished or failed generation cannot replace the prior active warnings.
DELETE remains HTTP 204 with an empty body and removes exactly one explicit
source after its tombstone publication succeeds.

## 5. RAG answer route

```python
class AskRagRequest(BaseModel):
    question: str = Field(min_length=1, max_length=4_000)
    similarity_top_k: int = Field(default=5, ge=1, le=50)


class AskRagResponse(BaseModel):
    status: Literal["answered", "no_match"]
    answer: str
    sources: list[SourceCitation]


@router.post("/rag/ask", response_model=AskRagResponse)
async def ask_rag_route(
    request_body: AskRagRequest,
    services: AppServices = Depends(get_services),
) -> AskRagResponse:
    # Added JSON-only answer surface: all retrieval/synthesis stays in the RAG workflow.
    """Return a project DTO; never expose a LlamaIndex response object."""
```

| Outcome | Response rule |
| --- | --- |
| grounded answer | `200`, `status: "answered"`, non-empty answer, safe citations |
| no relevant source | `200`, `status: "no_match"`, safe non-empty explanation, `sources: []`; never a silent empty answer |
| excerpt | workflow truncates exact Markdown text to at most 500 Unicode characters before DTO construction |
| top-k | explicit bounded input; it must not exceed configured `RERANK_CANDIDATE_TOP_K` |

`RagAnswer` therefore carries an `answered` / `no_match` status. The API is a projection of that DTO; it does not run its own retrieval or prompt logic.

## 5.1 Agent chat route

```python
class AgentChatRequest(AskRagRequest):
    """One stateless grounded Agent turn."""


@router.post("/agent/chat", response_model=AskRagResponse)
async def agent_chat_route(
    request_body: AgentChatRequest,
    services: AppServices = Depends(get_services),
) -> AskRagResponse:
    """Delegate to the injected LangChain Agent workflow."""
```

The Agent has exactly one injected tool: the typed RAG answer workflow. It has
no conversation ID/history, filesystem access, provider key, Chroma client, or
LlamaIndex index. Its final free-form text never supplies citations: the
workflow returns the `RagAnswer` captured from the required tool call. If no
source matches, it returns the normal `200` no-match response and must not use
general LLM knowledge as a fallback. An Agent that omits its required tool is
unavailable (`503`), rather than permitted to fabricate an answer.

## 6. Error mapping

Framework validation is converted to the standard error envelope; field-level details are logged with request ID, not returned.

| Domain failure | HTTP | Code |
| --- | ---: | --- |
| body validation, unsafe filename, bad extension, invalid UTF-8 | 422 | `validation_error`, `invalid_document_name`, `unsupported_document_type`, `invalid_document_encoding` |
| local document extension unsupported | 422 | `UNSUPPORTED_DOCUMENT_TYPE` |
| local document media type mismatch | 422 | `DOCUMENT_MEDIA_MISMATCH` |
| local document resource limit | 422 | `SOURCE_LIMIT_EXCEEDED` |
| fixed-directory document absent | 404 | `document_not_found` |
| duplicate document indexing lease | 409 | `document_indexing_in_progress` |
| embedding, Chroma, or SQLite unavailable | 503 | `embedding_unavailable`, `vector_store_unavailable`, `metadata_store_unavailable` |
| collection/config incompatibility | 503 | `rag_configuration_unavailable` |
| requested final top-k exceeds reranking candidates | 422 | `rerank_candidate_limit_exceeded` |
| Cohere transport failure | 503 | `reranker_network_unavailable` |
| Cohere API, service, or rate-limit failure | 503 | `reranker_service_unavailable` |
| retrieval or synthesis failure | 503 | `rag_retrieval_unavailable`, `rag_synthesis_unavailable` |
| unhandled failure | 500 | `internal_error` |

The API handler logs once with request ID, route, safe domain code, and cause type. Never log question/document text, prompt, API key, base URL, or provider payload. Client messages are fixed safe text and never reveal a physical path.

## 7. Required tests and forbidden patterns

| Test | Assertion |
| --- | --- |
| lifespan | fake services build once; startup failure creates no ready app |
| health | returns only `{"status":"ok"}` and touches no provider/store fake |
| index | indexed, unchanged, zero-chunk, validation, missing, conflict, unavailable mappings retain the envelope |
| ask | bounded top-k reaches workflow; answered citations and explicit no-match are correct; failures map safely |
| middleware | generated/validated request ID returns on success and error; sensitive content is absent |
| architecture | routes import no provider, Chroma, SQLite, or LlamaIndex client module |

Forbidden: `UploadFile`, arbitrary paths, `BackgroundTasks`, queues, SSE/WebSocket, direct `HTTPException` outside API handlers, response models built from database/LlamaIndex objects, `except Exception: return []`, or disabling Pydantic validation to pass infrastructure through routes.
