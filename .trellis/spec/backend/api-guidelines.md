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

Use for the single-user local React console that manages Markdown, local text PDF, and UTF-8 CSV sources and reads invocation traces.

### 2. Signatures

`GET/POST /api/documents`, `GET/DELETE /api/documents/{document_id}`, `POST /api/documents/{document_id}/index`, `GET /api/traces`, and `GET /api/traces/{trace_id}`. `/api/rag/ask` and `/api/agent/chat` share handlers with their legacy paths.

### 3. Contracts

Upload uses `X-File-Name`, a raw body, and the extension's canonical `Content-Type`: `.md` -> `text/markdown`, `.pdf` -> `application/pdf`, `.csv` -> `text/csv`. Limits are 2 MiB Markdown; 50 MiB / 500 pages / 20 MiB extracted PDF text; and 20 MiB / 100,000 rows / 256 columns / 64 KiB cells for CSV. Summary DTOs expose `media_type` and `has_warnings`; details expose ordered active-generation diagnostics plus page/row provenance. Retrieval candidates expose the persisted ordered `spans` so evaluation can compare page/row provenance without chunk IDs. Trace DTOs expose question, answer, source excerpts, model, safe error category, and measured stage durations. The console is local-only. FastAPI is API-only: it never mounts `src/frontend/dist`, serves browser assets, or returns the SPA for an unmatched path. Vite serves the development frontend on port 5173 and proxies `/api` to FastAPI on port 8000.

### 4. Validation & Error Matrix

| Condition | HTTP / code |
| --- | --- |
| unsafe filename, invalid UTF-8, or invalid content | 422 / `invalid_document` |
| unsupported extension | 422 / `UNSUPPORTED_DOCUMENT_TYPE` |
| extension/media mismatch | 422 / `DOCUMENT_MEDIA_MISMATCH` |
| upload or Parser resource limit | 422 / `SOURCE_LIMIT_EXCEEDED` |
| known PDF/CSV parse failure | 422 / stable Parser code |
| missing document or trace | 404 / stable not-found code |
| unmatched backend path, including frontend routes/assets | 404 / FastAPI JSON `Not Found` |
| duplicate file or busy document | 409 / `document_conflict` |
| SQLite or Chroma failure | 503 / `document_service_unavailable` |

### 5. Good / Base / Bad Cases

- Good: route validates extension plus canonical media type and invokes an injected document/trace service.
- Base: empty document/trace lists return `[]`; `/`, `/documents`, and `/assets/*` return JSON 404 responses.
- Bad: route opens paths, imports PyMuPDF/CSV parsing, calls Chroma, accepts a directory/list delete, or adds a catch-all route that returns frontend HTML.

### 6. Tests Required

Test legacy query compatibility, `/api` aliases, three canonical upload types, unsupported/media-mismatched/oversized errors, Parser error mapping, diagnostics/provenance DTOs, retrieval candidate spans, single-document delete, corrupt trace isolation, safe trace projection, standard error envelopes, and the API-only boundary. A successful delete test must assert HTTP 204 with an empty body and exactly one workflow delegation for the requested document ID; workflow coverage must prove one explicit supported source plus its vector and SQLite records are removed. The boundary test must assert that `/`, a frontend route, and an asset path return 404 JSON while `GET /api/documents` still reaches its handler.

### 7. Wrong vs Correct

```python
# Wrong: backend catch-all turns misspelled API URLs into successful HTML responses,
# or the router calls pymupdf.open(request.body()).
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

## 12. Scenario: Health, admin maintenance, and resumable reindex

### 1. Scope / Trigger

Use this contract when exposing dependency readiness, an administrator-driven
recovery/GC/rebuild, or automatic chunk-policy reconciliation. Startup may
resume an explicit job or create one policy-scoped job for exact indexed
mismatches; it must never create an unfiltered all-document job.

### 2. Signatures

```python
POST /api/admin/reindex {"document_ids": ["..."] | null} -> 202 ReindexJobResponse
POST /api/admin/rebuild -> 202 ReindexJobResponse
GET  /api/admin/reindex/{job_id} -> ReindexJobResponse

create_reindex_job(document_ids, requested_by="admin") -> ReindexJobSnapshot
create_reindex_job_if_absent(document_ids, requested_by="policy:<version>") -> ReindexJobSnapshot
reconcile_policy(policy_version) -> ReindexJobSnapshot | None
claim_reindex_items(worker_id, limit, max_retries) -> tuple[ReindexItemClaim, ...]
renew_reindex_item_claim(claim) -> ReindexItemClaim
mark_reindex_item_succeeded(claim) / mark_reindex_item_failed(claim, error_code)
```

Root `/admin/...` aliases remain available. `GET /health/ready` is public and
summary-only; `GET /health/detail` requires `X-Admin-Token`.

### 3. Contracts

- Readiness runs SQL, three Chroma collection, embedding, LLM, remote reranker,
  reindex heartbeat, recovery backlog, and local model-installation probes
  concurrently with per-probe timeouts.
- SQL, Chroma, embedding, and LLM are required. A required failure returns
  `unready` with HTTP 503; an optional failure returns `degraded` with HTTP 200.
- Job responses expose counts, percentage, timestamps, and per-document
  `state`, `retry_count`, and safe `error_code`; they never expose exception
  text, stack traces, tokens, provider bodies, or local paths.
- `reindex_job_items.claim_token` is a random string fencing token. Claim,
  renew, success, and failure use SQL CAS against that token. Do not use
  `updated_at` as fencing identity: MySQL `DATETIME` precision can collapse
  distinct claims. `updated_at` is only the stale-claim/heartbeat clock.
- A long-running document renews its item claim and worker heartbeat before the
  stale interval. Cancellation may leave `RUNNING`; a later worker safely
  resets stale work and issues a new token.
- Lifespan reconciliation runs before the worker starts. It selects only
  `status="indexed"` documents whose stored `chunking_policy_version` differs
  from the current policy, uses `requested_by="policy:<version>"`, and reuses an
  existing `PENDING`/`RUNNING` job for that requester across restarts.
- The frontend keeps the admin token only in component state and request
  headers, never in URLs, local storage, logs, or TanStack Query keys.

### 4. Validation & Error Matrix

| Condition | Required result |
| --- | --- |
| missing/invalid admin token | 401 / `admin_unauthorized` |
| blank, oversized, or more than 500 document IDs | 422 / stable validation code |
| unknown job | 404 / `reindex_job_not_found` |
| unavailable SQL/workflow | 503 with standard safe envelope |
| provider/worker/model optional probe failure | readiness 200 / `degraded` |
| SQL/Chroma/embedding/LLM probe failure | readiness 503 / `unready` |
| stale worker attempts completion | reject CAS with `StaleFencingTokenError` |
| document exception | persist allowlisted safe code; retry to configured bound |
| no indexed policy mismatch at startup | create no job; start the worker normally |
| active job already exists for current policy | reuse it; do not duplicate work |

### 5. Good / Base / Bad Cases

- Good: startup finds two indexed old-policy documents, creates one policy job
  for those IDs, and a restart reuses that active job.
- Base: no policy mismatch creates no job; an explicit empty admin rebuild
  completes at 100%.
- Bad: startup reindexes current/failed documents, duplicates an active policy
  job, a timestamp fences workers, or an API returns raw exception text.

### 6. Tests Required

- Migration-backed repository tests assert duplicate document deduplication,
  claim renewal, restart recovery, old-token rejection, retry counts, terminal
  partial success, workspace scoping, heartbeat, and recovery backlog.
- Worker tests use fake documents/providers and assert bounded concurrency,
  safe error classification, explicit admin scope, exact policy-mismatch scope,
  active-job reuse, and no network.
- API tests assert root/API aliases, omitted additive fields, token rejection,
  404, 202, safe progress projection, and no secret/stack leakage.
- Health tests assert timeout concurrency, required/optional HTTP semantics,
  complete required flags, and sanitized provider exceptions.
- Frontend tests assert Zod decoding, HTTP 503 health-report decoding, header-only
  authorization, polling terminal state, and desktop/mobile no-overflow layouts.

### 7. Wrong vs Correct

Wrong: `UPDATE reindex_job_items ... WHERE updated_at = :claimed_at`, then run a
full rebuild of every document during lifespan startup.

Correct: persist a random `claim_token`, renew its stale clock during work, CAS
terminal writes by token, and reconcile with
`status == "indexed" and stored_policy != current_policy` before reusing one
active `policy:<version>` job.

## Scenario: Retrieval diagnostics and context-budget API

### 1. Scope / Trigger

Use when exposing retrieval evidence before answer synthesis or changing the
RAG retrieve/answer boundary.

### 2. Signatures

```python
POST /api/rag/retrieve -> RagRetrieveResponse
POST /rag/retrieve     -> RagRetrieveResponse

RetrieveRagWorkflow.retrieve(
    *, question: str, options: QueryOptions, context: InvocationContext
) -> RagRetrievalResult
```

### 3. Contracts

- The route invokes one injected retrieval workflow and never calls the answer generator.
- Requests accept the existing bounded question/mode/final top-k plus optional
  `candidate_top_k` and `max_input_tokens`; clients may reduce, never raise,
  composition-owned ceilings.
- Responses expose active vector route, stable logical record ID, one-based raw
  rank, raw score, mapped chunk IDs, fused candidates, pre/post rerank ranks,
  positive-is-upward rank delta, dedup occurrence count, route scores, source
  offsets, and inclusion/exclusion reason.
- Candidate excerpts are at most 500 characters. Do not return prompts, full
  chunks, physical vector IDs, absolute paths, provider bodies, or exceptions.
- `RagAnswer` reuses the same retrieval result and cites only budget-included
  chunks; reranker/provider failure is never converted to `no_match`.

### 4. Validation & Error Matrix

| Condition | Required result |
| --- | --- |
| invalid question or Pydantic bounds | 422 / `validation_error` |
| final top-k exceeds effective candidates | 422 / `rerank_candidate_limit_exceeded` |
| max input tokens is not above answer reserve or exceeds server max | 422 / `context_budget_limit_exceeded` |
| missing injected retrieval service | 503 / `rag_unavailable` |
| vector/retrieval failure | 503 / `rag_unavailable`; never empty success |

### 5. Good / Base / Bad Cases

- Good: `/rag/retrieve` returns raw route scores and ranks, rerank movement,
  dedup metadata, and a budget total without a generation call.
- Base: no budgeted chunks returns `no_match` while explaining candidate
  exclusion as `context_budget`.
- Bad: query Chroma/SQL from the router, return full prompt text, or silently
  use vector order after reranker failure.

### 6. Tests Required

- Test both aliases, no generator invocation, request-ID propagation, 500-char
  excerpt, all limit boundaries, rank delta, dedup count, budget exclusion, and
  safe errors.
- Preserve existing `/rag/ask` and Agent response tests.

### 7. Wrong vs Correct

Wrong: `router -> Chroma.search(...)` and `return source_nodes[:top_k]`.

Correct: `router -> injected RetrieveRagWorkflow -> bounded DTO projection`;
`MixedAnswerWorkflow` consumes that same result before generation.
