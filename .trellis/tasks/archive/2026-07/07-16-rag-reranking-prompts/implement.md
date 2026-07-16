# Cohere Reranking Implementation Plan

1. Add the narrow LlamaIndex Cohere reranker dependency and extend `.env.example`
   plus composition settings with validated Cohere API key, model, and M.
   - Verify settings tests cover missing/invalid values without loading `.env`.
2. Extend typed contracts with reranker domain failures and inject a
   per-request postprocessor factory into `LlamaIndexAnswerWorkflow`.
   - Verify fake query engines receive `similarity_top_k=M` and a postprocessor
     sized to N.
3. Map Cohere SDK API failures and `httpx` transport failures separately in
   the workflow, with no fallback to vector order.
   - Verify fake exceptions preserve the two typed outcomes and no provider
     details cross the boundary.
4. Pass non-secret M through `AppServices`; add safe API validation for N > M
   to both direct and Agent routes.
   - Verify `422` error envelope, valid reranked result, Agent path, no-match,
     and both `503` codes using fakes.
5. Update the RAG/API contracts and backend spec, then run the full quality
   gate and architecture-import checks.

## Validation

```powershell
uv run ruff check src tests
uv run mypy src tests
uv run pytest
```

## Review Gates

- Verify only composition reads `COHERE_*` settings.
- Verify neither `api/` nor `agents/` imports Cohere, Chroma, or LlamaIndex
  index construction.
- Verify N > M is rejected before provider invocation.
- Verify no test contacts Cohere and no error contains a key, question,
  document, or provider body.

## Rollback

Remove the dependency and Cohere composition/workflow/API wiring. No storage,
index, or database rollback is required.
