# Cohere RAG reranking

## Goal

Improve the relevance of each RAG answer by reranking retrieved Markdown
chunks with Cohere before LlamaIndex synthesizes the response.

## Confirmed Facts

- `LlamaIndexAnswerWorkflow` currently passes only `similarity_top_k` to
  `VectorStoreIndex.as_query_engine()` and maps the response into `RagAnswer`.
- `/rag/ask` and `/agent/chat` both reach that one typed workflow; the Agent
  has no direct retrieval or provider access.
- Cohere Rerank supports Chinese. Its LlamaIndex postprocessor package is
  compatible with the repository's current `llama-index-core` dependency.
- Existing API validation permits `similarity_top_k` from 1 to 50; it remains
  the final number of citations returned after reranking.

## Requirements

- Add Cohere remote reranking behind the composition boundary. Only
  composition may read `COHERE_API_KEY`, `COHERE_RERANK_MODEL`, and
  `RERANK_CANDIDATE_TOP_K` from `.env`.
- The Cohere model name is required and configurable, not hard-coded, because
  the user's free-tier key determines model availability.
- For every direct RAG and Agent query, retrieve M candidates from the vector
  store, rerank them with Cohere, then return the client's requested N final
  sources. Do not provide a vector-order-only bypass.
- Keep M configurable as `RERANK_CANDIDATE_TOP_K`; reject a request where
  final N (`similarity_top_k`) exceeds M with a safe `422` response. Do not
  increase M dynamically per request.
- Translate network transport failures to `503` with
  `reranker_network_unavailable`; translate Cohere API, service, and
  rate-limit failures to `503` with `reranker_service_unavailable`.
- Errors, responses, and logs must not disclose the Cohere API key, provider
  body, prompt, question, or raw document text.
- Default tests use fakes and make no Cohere or other paid network calls.

## Acceptance Criteria

- [ ] Valid Cohere settings are loaded only by composition; missing/invalid
      settings prevent a ready application without exposing the API key.
- [ ] RAG queries retrieve configured M candidates, apply Cohere reranking,
      and preserve the typed `RagAnswer`, source IDs, and no-match behavior.
- [ ] Both `/rag/ask` and `/agent/chat` reject N > M with `422` and use the
      reranked RAG workflow for valid requests.
- [ ] Cohere API/service and network transport failures have their distinct
      typed, secret-safe `503` responses; neither falls back to vector order.
- [ ] Unit and API tests prove the contracts without a network call.

## Out of Scope

- Prompt templates; they will be planned in a separate task.
- Per-call trace logging; a later project will add that instrumentation.
- Local reranker models, multi-provider fallback, client-side reranker
  selection, retries that make hidden extra calls, and changes to indexing or
  persisted Chroma/SQLite data.
