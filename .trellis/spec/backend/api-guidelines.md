# FastAPI MVP Guidelines

Source of truth: [FastAPI MVP interface contract](../../../docs/fastapi-api-design.md).

## 1. Scope / Trigger

Read before adding or changing a FastAPI route, DTO, lifespan dependency, or HTTP error handler. The MVP surface is `GET /health`, `POST /documents/index`, `POST /rag/ask`, and stateless `POST /agent/chat`.

## 2. Signatures

```python
# Added route boundary: routes depend on project workflows, not infrastructure clients.
def create_app() -> FastAPI: ...
def get_services(request: Request) -> AppServices: ...
async def index_document_route(request_body: IndexDocumentRequest,
                               services: AppServices = Depends(get_services)) -> IndexDocumentResponse: ...
async def ask_rag_route(request_body: AskRagRequest,
                        services: AppServices = Depends(get_services)) -> AskRagResponse: ...
```

## 3. Contracts

- Lifespan builds configuration, embedding, Chroma, SQLite, LlamaIndex, and workflows once; routes receive `AppServices` only.
- Index accepts one `file_name`; ask accepts `question` and bounded `similarity_top_k` (1–50, default 5).
- Ask returns explicit `answered` or `no_match`; citations contain relative path, IDs, score, and an excerpt of at most 500 characters.
- Every success/error response includes `X-Request-ID`; errors use `{ "error": { "code", "message" } }`.

## 4. Validation & Error Matrix

| Condition | HTTP / code |
| --- | --- |
| request or fixed-directory filename invalid | `422` / stable validation code |
| document missing | `404` / `document_not_found` |
| same document already indexing | `409` / `document_indexing_in_progress` |
| provider, Chroma, SQLite, retrieval, or synthesis unavailable | `503` / typed stable code |
| uncaught fault | `500` / `internal_error` |

## 5. Good / Base / Bad Cases

- Good: route validates DTO, calls a workflow, maps a project result/error, and logs once at the HTTP boundary.
- Base: unchanged source returns `200` with `status: "unchanged"`; no-match RAG returns explicit `200` with `status: "no_match"`.
- Bad: router opens a file, calls Chroma/OpenAI/LlamaIndex, exposes an absolute path, or converts a failure into an empty list.

## 6. Tests Required

- Test lifespan success/failure, health non-probing behavior, all index and ask outcomes, error envelope, request-ID propagation, bounded excerpt, and no sensitive response content.
- Architecture tests must prove route modules do not import infrastructure clients.

## 7. Wrong vs Correct

### Wrong

```python
# Wrong: API owns infrastructure and bypasses the documented workflow.
client = chromadb.PersistentClient()
```

### Correct

```python
# Correct: API invokes the injected workflow through the application container.
result = await services.answer_rag(request_body.question, request_body.similarity_top_k)
```

## 8. Scenario: Stateless LangChain Agent chat

### 1. Scope / Trigger

Use this contract when adding an Agent-backed endpoint. The MVP supports only
`POST /agent/chat`; it is a single request/response turn with no history,
memory, arbitrary tools, streaming, or direct infrastructure access.

### 2. Signatures

```python
class AgentChatRequest(BaseModel):
    question: str = Field(min_length=1, max_length=4_000)
    similarity_top_k: int = Field(default=5, ge=1, le=50)

async def chat_with_agent(*, question: str, options: QueryOptions) -> RagAnswer: ...
```

### 3. Contracts

- `agents/` registers exactly one LangChain tool: the injected typed RAG
  answer port. It cannot receive an index, Chroma client, SQLite repository,
  environment mapping, or provider key.
- The Agent prompt requires that tool before a reply. The workflow returns the
  captured `RagAnswer` and its original citations, not model-invented source
  claims or the unstructured final Agent message.
- Define that prompt in `src/backend/prompt/` with a LangChain
  `ChatPromptTemplate`, then render it to the `SystemMessage` accepted by
  `create_agent`; do not keep an independent hand-written system-prompt string
  in the Agent runtime.
- A `no_match` tool result remains `200` with `status: "no_match"`; there is
  no general-knowledge fallback.

### 4. Validation & Error Matrix

| Condition | HTTP / code |
| --- | --- |
| blank/oversized question or invalid top-k | `422` / `validation_error` |
| Agent fails to call exactly one RAG tool | `503` / `rag_unavailable` |
| typed retrieval or synthesis failure | `503` / `rag_unavailable` |
| RAG no-match | `200` / `no_match` with no sources |

### 5. Good / Base / Bad Cases

- Good: `/agent/chat` → Agent → one RAG tool → captured `RagAnswer` → safe
  HTTP DTO.
- Base: the only tool returns `no_match`; the endpoint returns the same typed
  outcome without asking the base model for general knowledge.
- Bad: route or Agent directly constructs `ChatOpenAI`, `VectorStoreIndex`, or
  Chroma; or trusts citations emitted in free-form Agent text.

### 6. Tests Required

- Fake Agent runtime calls the injected tool once and the response preserves
  the tool's original `RagAnswer`/source IDs.
- Tool-skipping runtime raises a typed grounding error.
- API tests prove `/agent/chat` validates input, returns a request ID, maps
  unavailable failures safely, and make no provider request.

### 7. Wrong vs Correct

```python
# Wrong: accepts source claims from the Agent's unstructured final message.
return RagAnswer(status="answered", answer=agent_text, sources=agent_sources)

# Correct: return only the typed result captured when the required tool ran.
if len(captured) != 1:
    raise AgentGroundingError()
return captured[0]
```

## 9. Scenario: Cohere reranking

### 1. Scope / Trigger

Use this contract when RAG answers must rerank vector candidates with Cohere.
It applies equally to `/rag/ask` and the Agent's typed RAG tool.

### 2. Signatures

```python
class AppServices:
    rerank_candidate_top_k: int

async def answer(*, question: str, options: QueryOptions) -> RagAnswer: ...
```

### 3. Contracts

- Composition alone reads `COHERE_API_KEY`, `COHERE_RERANK_MODEL`, and
  `RERANK_CANDIDATE_TOP_K` (1–50).
- A query retrieves M configured candidates, Cohere reranks them, then returns
  N requested sources. N is `similarity_top_k` and must be no greater than M.
- The route/Agent never receives a Cohere client, model, key, or raw result.

### 4. Validation & Error Matrix

| Condition | HTTP / code |
| --- | --- |
| N > M | `422` / `rerank_candidate_limit_exceeded` |
| Cohere transport failure | `503` / `reranker_network_unavailable` |
| Cohere API, service, or rate-limit failure | `503` / `reranker_service_unavailable` |

### 5. Good / Base / Bad Cases

- Good: a route validates N before invoking the typed RAG workflow.
- Base: no retrieved candidates remains a typed `no_match` response.
- Bad: silently returning vector-order results when Cohere fails, or exposing
  provider bodies, API keys, questions, or raw chunks.

### 6. Tests Required

- Fake query-engine tests assert M is used for retrieval and N builds the
  reranker postprocessor.
- API tests assert both routes reject N > M and map network/service failures
  to their separate safe envelopes without any provider request.

### 7. Wrong vs Correct

```python
# Wrong: bypasses the agreed quality path after a reranker failure.
return vector_results[:options.similarity_top_k]

# Correct: preserve the typed failure for API translation.
raise RerankerServiceError() from error
```

## 10. Scenario: Local debug-console API

### 1. Scope / Trigger

Use for the single-user local React console that manages Markdown sources and reads invocation traces.

### 2. Signatures

`GET/POST /api/documents`, `GET/DELETE /api/documents/{document_id}`, `POST /api/documents/{document_id}/index`, `GET /api/traces`, and `GET /api/traces/{trace_id}`. `/api/rag/ask` and `/api/agent/chat` share handlers with their legacy paths.

### 3. Contracts

Upload uses `Content-Type: text/markdown`, `X-File-Name`, and a raw body of at most 2 MiB. Document DTOs expose relative names, safe state, counts, hashes, timestamps, and chunks. Trace DTOs expose question, answer, source excerpts, model, safe error category, and measured stage durations. The console is local-only. FastAPI is API-only: it never mounts `src/frontend/dist`, serves browser assets, or returns the SPA for an unmatched path. Vite serves the development frontend on port 5173 and proxies `/api` to FastAPI on port 8000.

### 4. Validation & Error Matrix

| Condition | HTTP / code |
| --- | --- |
| unsafe/non-Markdown/invalid UTF-8/oversized upload | 422 / `invalid_document` |
| missing document or trace | 404 / stable not-found code |
| unmatched backend path, including frontend routes/assets | 404 / FastAPI JSON `Not Found` |
| duplicate file or busy document | 409 / `document_conflict` |
| SQLite or Chroma failure | 503 / `document_service_unavailable` |

### 5. Good / Base / Bad Cases

- Good: route validates HTTP values and invokes an injected document/trace service.
- Base: empty document/trace lists return `[]`; `/`, `/documents`, and `/assets/*` return JSON 404 responses.
- Bad: route opens paths, parses raw log files, calls Chroma, accepts a directory/list delete, or adds a catch-all route that returns frontend HTML.

### 6. Tests Required

Test legacy query compatibility, `/api` aliases, upload validation, single-document delete, corrupt trace isolation, safe trace projection, standard error envelopes, and the API-only boundary. A successful delete test must assert HTTP 204 with an empty body and exactly one workflow delegation for the requested document ID; workflow coverage must prove one explicit Markdown file plus its vector and SQLite records are removed. The boundary test must assert that `/`, a frontend route, and an asset path return 404 JSON while `GET /api/documents` still reaches its handler.

### 7. Wrong vs Correct

```python
# Wrong: backend catch-all turns misspelled API URLs into successful HTML responses.
@app.get("/{full_path:path}")
async def frontend_fallback(full_path: str) -> Response:
    return FileResponse(frontend_dist / "index.html")

# Correct: register only explicit API routes and let FastAPI return JSON 404.
@app.get("/api/documents")
def list_documents(...) -> list[DocumentSummaryResponse]:
    ...
```

## 11. Scenario: Secure local reranker management

### 1. Scope / Trigger

Use only for explicit administrator model installation. Normal RAG and Agent
queries never download a model.

### 2. Signatures

`GET /api/admin/reranker`, `POST /api/admin/reranker/install`, and
`POST /api/admin/reranker/cancel` are additive endpoints with root aliases.
Every request requires `X-Admin-Token`; install accepts a strict boolean
`confirm` plus the fixed repository/revision identity.

### 3. Contracts

- Status returns `status`, `repository`, `revision`, `progress`, and `error_code`.
- Installation returns `202`; status polling reports bounded progress.
- The UI keeps the admin token only in component state and sends it only in the header.
- Verified files live in immutable version directories; atomic `current.json` replacement publishes one.

### 4. Validation & Error Matrix

| Condition | HTTP / code |
| --- | --- |
| missing or invalid token | 401 / `admin_unauthorized` |
| disabled feature/download switch | 503 / `install_disabled` |
| missing/non-boolean confirmation | 422 / `confirmation_required` or `validation_error` |
| wrong repository or mutable revision | 422 / `repository_not_allowed` or `revision_not_allowed` |
| concurrent install | 409 / `install_in_progress` |

### 5. Good / Base / Bad Cases

- Good: download to a sibling temporary directory, verify all hashes, publish an immutable version, then replace the pointer.
- Base: cancellation waits for the worker and explicit cleanup while the previous pointer remains active.
- Bad: accepting arbitrary repositories/branches or calling a downloader from query-time fallback.

### 6. Tests Required

Offline tests assert authorization, strict confirmation, allowlist/revision,
hash mismatch, pointer publish failure, cancellation cleanup, idempotency,
`local_files_only=True`, API aliases, and frontend token/consent behavior.

### 7. Wrong vs Correct

Wrong: call `snapshot_download` or `urlopen` from `FallbackReranker` during a query.

Correct: the admin installer atomically selects a verified immutable version;
`LocalBgeReranker` resolves only `current.json` and loads locally.
