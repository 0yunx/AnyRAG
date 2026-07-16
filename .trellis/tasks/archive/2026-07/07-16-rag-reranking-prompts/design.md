# Cohere Reranking Design

## Scope

Add mandatory, remote Cohere reranking to the typed RAG answer path. Prompt
templates and tracing are deliberately deferred.

## Data Flow and Boundaries

```text
API request (N = similarity_top_k)
  -> API validates N <= configured M
  -> AnswerRagWorkflow
    -> VectorStoreIndex query engine (retrieves M)
      -> injected Cohere node postprocessor (returns N)
        -> LlamaIndex synthesis
          -> typed RagAnswer -> safe API projection
```

- `composition.py` remains the sole environment reader. It validates immutable
  `RerankSettings` (`COHERE_API_KEY`, `COHERE_RERANK_MODEL`,
  `RERANK_CANDIDATE_TOP_K`) and constructs the Cohere postprocessor factory.
- `workflows/rag_answer.py` owns query-engine creation. It receives only the
  injected factory and M; it never reads environment variables or constructs a
  Cohere client.
- `api/app.py` receives the non-secret M through `AppServices`, rejects N > M
  before calling either direct RAG or Agent chat, and maps typed failures to
  safe error envelopes.
- The Agent retains its existing single typed RAG tool. It receives no
  Cohere, LlamaIndex index, or settings object.

## Cohere Integration

Use the narrow `llama-index-postprocessor-cohere-rerank` package and its
`CohereRerank` node postprocessor. Composition supplies the API key and model
explicitly and creates a per-request postprocessor with `top_n=N` and one
attempt. This prevents implicit environment reads and avoids hidden retries
that consume the user's free allowance. The workflow supplies
`similarity_top_k=M` and this postprocessor to `as_query_engine()`.

The optional package owns Cohere SDK details; only the workflow imports
LlamaIndex query types. No new persistent storage or index migration is
needed.

## Contracts

```python
@dataclass(frozen=True)
class RerankSettings:
    api_key: str
    model: str
    candidate_top_k: int

class RerankerNetworkError(RuntimeError): ...
class RerankerServiceError(RuntimeError): ...

class AppServices:
    answer_rag: AnswerRagWorkflow
    chat_agent: AgentChatWorkflow
    rerank_candidate_top_k: int
```

- M is a positive bounded setting; API N remains in `1..50` and must be no
  greater than M.
- Missing settings are `RagConfigurationError` at startup.
- Cohere API errors (including rate limiting) become `RerankerServiceError`.
  `httpx` transport failures become `RerankerNetworkError`.
- Both domain errors become `503` with their respective stable code; raw
  exception contents are logged nowhere and returned nowhere.
- Empty retrieval remains the existing typed `no_match` and does not fabricate
  an answer or call a fallback path.

## Compatibility and Rollback

The routes, `RagAnswer`, request shapes, Chroma collection, and SQLite schema
remain compatible. The only new runtime requirements are the three Cohere
environment variables and the narrow dependency. Rollback removes the
postprocessor/factory wiring and restores the former direct query-engine
construction; no data migration is necessary.
