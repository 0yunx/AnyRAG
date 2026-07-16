# RAG Invocation Tracing Implementation Plan

1. Add `backend.logging` contracts and an atomic local JSON sink.
   - Define invocation context, record lifecycle, token/stream/error mapping,
     and non-fatal write behavior.
   - Test started/succeeded/failed replacement, UTF-8 content, directory
     layout, and a simulated write failure.

2. Add the LangChain callback adapter.
   - Record every model callback run, complete `AIMessage` fields, tool-call
     arguments, normalized usage, and partial stream aggregation without a
     chunk list.
   - Test invoke output, tool calls, unavailable usage, streaming aggregation,
     and partial streaming failure with offline LangChain value objects.

3. Propagate `InvocationContext` through API, Agent, and RAG workflow ports.
   - Pass callbacks only in the request-local `agent.ainvoke()` config.
   - Verify `/agent/chat` and `/rag/ask` retain their response contracts and
     share the HTTP request ID with downstream records.

4. Instrument `LlamaIndexAnswerWorkflow` at project-owned stages.
   - Record success/no-match output and typed retrieval, rerank, synthesis, and
     source-mapping failures without raw questions/chunks/provider bodies.
   - Extend offline workflow tests for direct and Agent-mediated correlation.

5. Wire configuration and runtime paths.
   - Add `INVOCATION_LOG_DIRECTORY` with `data/logs` default, update
     `.env.example`, and add `data/logs/` to `.gitignore` without changing the
     user's existing ignore entry.

6. Verify the full change.
   - Run `uv run ruff check .`.
   - Run `uv run mypy`.
   - Run `uv run pytest`.
   - Inspect generated temporary-test JSON to confirm no input question,
     credentials, raw retrieved chunks, or provider body is recorded.

## Risk And Rollback Points

- Callback signature/version mismatch: keep all LangChain imports in one
  adapter and cover the installed versions with direct callback tests.
- Logging I/O affecting request behavior: the sink catches only its own I/O
  and serialization failures; business exceptions remain unchanged.
- Duplicate records: LangChain owns model callbacks; LlamaIndex owns one RAG
  workflow record.  Neither logs the other's operation.
- Rollback can remove each integration independently while retaining the shared
  sink.  Do not delete generated runtime directories during rollback.
