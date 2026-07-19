# Backend Error Handling

## Boundary rule

Low-level RAG modules raise typed domain failures. FastAPI translates known failures to HTTP responses. Do not return HTTPException from loaders, parsers, embeddings, vector storage, or workflows.

## Categories

- Invalid request, unsupported type, or unsafe source path: 400/422.
- Missing document, collection, or job: 404.
- State conflict such as an active duplicate ingestion: 409.
- Unavailable provider, parser, ChromaDB, or SQLite: 503 when retry may work.
- Unexpected failure: log with correlation ID and return 500.

## Response contract

    {
      "error": {
        "code": "unsupported_document_type",
        "message": "Only Markdown documents are supported in the MVP."
      }
    }

The code is stable for clients. The message is safe to show. Responses must never reveal stack traces, paths, provider payloads, credentials, or document content.

Validate external input at the FastAPI boundary, preserve the cause through exception chaining where useful, and log the error once where it becomes HTTP. Never use broad exception swallowing: it hides partial ingestion and conflates failures with empty retrieval.

## Scenario: Cached LLM processing

### 1. Scope / Trigger

- Applies to graph extraction, description summarization, and retrieval keyword processing.

### 2. Signatures

- `retry_llm_call(operation, max_attempts=3, base_delay=1.0, max_delay=8.0)` owns retry budgets.
- `LlmCache.get(cache_key) -> str | None` and `LlmCache.put(cache_key, payload)` are async ports.

### 3. Contracts

- Cache keys include processing kind, normalized content SHA-256, model, prompt version, and schema version.
- SQL cache rows remain workspace-scoped. Only validated, canonical payloads may be written.
- Keyword failures in `mix` retrieval preserve direct retrieval and add a typed reason to diagnostics.

### 4. Validation & Error Matrix

- Timeout, connection failure, rate limit, or HTTP 5xx -> `LlmTransientError`; retry within the bounded budget.
- Authentication, configuration, HTTP 4xx, empty content, or invalid provider schema -> `LlmPermanentError`; do not retry.
- Invalid cached JSON/schema -> treat as a miss, call the provider, and replace only after validation.
- Cancellation -> propagate immediately and do not write cache state.

### 5. Good/Base/Bad Cases

- Good: a validated cache hit returns without a provider call.
- Base: a transient call succeeds after bounded backoff and writes one validated entry.
- Bad: malformed provider output is neither retried as transient nor cached.

### 6. Tests Required

- Assert transient retry counts and injected delays; assert permanent failures call once.
- Assert cache hits avoid provider calls and prompt/schema changes miss the old key.
- Assert malformed cache replacement, workspace isolation, and cancellation without writes.

### 7. Wrong vs Correct

Wrong: catch every provider exception as retryable or cache raw response text before parsing.

Correct: classify provider errors first, validate the result, then write the canonical payload.
