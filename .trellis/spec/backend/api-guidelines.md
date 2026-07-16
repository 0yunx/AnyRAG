# FastAPI MVP Guidelines

Source of truth: [FastAPI MVP interface contract](../../../docs/fastapi-api-design.md).

## 1. Scope / Trigger

Read before adding or changing a FastAPI route, DTO, lifespan dependency, or HTTP error handler. The MVP surface is only `GET /health`, `POST /documents/index`, and `POST /rag/ask`.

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
