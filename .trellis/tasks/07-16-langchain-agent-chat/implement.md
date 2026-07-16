# LangChain Agent Chat MVP Implementation Plan

## Implementation order

1. Extend typed composition settings with validated OpenAI-compatible LLM
   values and add the narrow LangChain/LlamaIndex LLM dependencies.
   - Verify: settings tests reject missing, invalid, or secret-leaking values.
2. Implement the LlamaIndex query/answer workflow and DTO/error mapping using
   injected index, embedding, and LLM dependencies.
   - Verify: fake query-engine responses map to `RagAnswer`, including sources
     and no-match.
3. Implement `agents/` with one async typed RAG tool and a stateless LangChain
   Agent factory/workflow. Preserve the typed result and reject a response that
   did not use the tool.
   - Verify: fake Agent invocation calls only the injected tool; no-match and
     unavailable cases stay typed and network-free.
4. Implement FastAPI application container, lifespan wiring, `/rag/ask`, and
   `/agent/chat` DTO/routes/error middleware.
   - Verify: API tests cover input bounds, request ID, grounded answer,
     no-match, and typed `503` failures without provider calls.
5. Run the full backend quality gate and trace the complete path:
   request → Agent → RAG tool → LlamaIndex query → source DTO → API response.

## Validation commands

```powershell
uv run ruff check src tests
uv run mypy src tests
uv run pytest
```

## Review gates

- Before modifying code, load `trellis-before-dev` and the backend API,
  LlamaIndex, configuration, error, logging, and quality specs.
- Confirm `agents/` has no direct Chroma, LlamaIndex index, or environment
  imports.
- Confirm all production provider calls are replaced by fakes in tests.
- Use `trellis-check` after implementation, then update code specs before the
  work commit.

## Rollback points

- Dependency/configuration step: revert the package and composition changes.
- API step: remove `/agent/chat` wiring while retaining direct RAG contracts.
- No database/Chroma migration is part of this task.
