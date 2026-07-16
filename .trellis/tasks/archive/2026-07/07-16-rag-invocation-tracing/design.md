# RAG Invocation Tracing Design

## Scope

Add local JSON invocation records for the two existing orchestration owners:

- LangChain: one record for each chat-model run made by the Agent.
- LlamaIndex: one record for each project RAG workflow invocation.

The implementation does not add LangSmith, a logging framework, or a global
LlamaIndex callback manager.  Cohere failures remain visible as typed stages in
the owning LlamaIndex record; a separate Cohere component trace is deferred.

## Source Boundaries

`src/backend/logging/` owns only the framework-neutral record envelope and
atomic JSON sink.  The LangChain callback adapter lives in `agents/`, where the
project already owns LangChain imports.

`api/` constructs an immutable invocation context from `X-Request-ID` and the
fixed route.  It passes that context explicitly to the Agent or RAG workflow;
no request-scoped global or `ContextVar` is introduced.

`agents/` passes a request-local callback handler in the `agent.ainvoke()`
config.  The handler receives every model start/end/error callback, so one
Agent turn may create multiple LangChain JSON files.

`workflows/` wraps `LlamaIndexAnswerWorkflow.answer()` in one project-owned
invocation run.  It updates the stage around validation, query-engine
construction, query execution, source mapping, and completion.  Typed reranker
errors select `rerank` error codes without inspecting provider bodies.

## Data Flow

```text
FastAPI X-Request-ID
        |
        v
InvocationContext(trace_id, route)
        |------------------------------|
        v                              v
LangChain Agent callback          LlamaIndexAnswerWorkflow
one JSON per model run            one JSON per RAG workflow
        |                              |
        +---------- data/logs/{component}/YYYY-MM-DD/{id}.json
```

The Agent tool passes the same context into `LlamaIndexAnswerWorkflow`, so its
records share a `trace_id` with the LangChain records.  Each record has its own
`invocation_id`.

## Record Lifecycle

An `InvocationRun` owns one mutable record and monotonic start time.  Creation
atomically writes `outcome=started`.  `succeed()` or `fail()` fills the final
time, duration, stage, output/token/error fields and atomically replaces the
same target file.

The sink writes UTF-8 JSON to a temporary sibling and replaces the target.
File-write failures are reported through Python logging as
`invocation_log_write_failed` and never replace the business result or original
exception.

## LangChain Mapping

The callback handler uses the LangChain `run_id` as `invocation_id` and keeps a
request-local map of active runs.  `on_chat_model_start` creates the started
record without serializing input messages.  `on_llm_end` selects the first
chat generation (the configured model uses `n=1`) and serializes the message
with `model_dump(mode="json")`.

For streaming callbacks, `on_llm_new_token` keeps one accumulated
`AIMessageChunk` plus `chunk_count`; chunks are not appended to a list.  On
completion, the aggregate is normalized to the same `AIMessage` field set as
an invoke result.  On error, the partial aggregate is retained with
`stream.completed=false`.

Top-level token fields mirror `message.usage_metadata`; they do not add values
from `response_metadata.token_usage` a second time.

## LlamaIndex Mapping

The LlamaIndex record uses `operation=rag_query`.  Its output contains the
final answer status/content, safe source identifiers/relative paths/scores, and
source count.  It does not store the input question, retrieved raw chunks, raw
provider response, or internal LlamaIndex objects.

The current query workflow does not expose reliable per-call token usage.
LlamaIndex records therefore use `tokens.availability=unavailable` until a
provider-supported usage hook is added.  This is preferable to guessing from
text or conflating LangChain Agent usage with RAG synthesis usage.

## Configuration

Add optional `INVOCATION_LOG_DIRECTORY`, defaulting to `data/logs`.  The value
is read and validated only in `composition.py`, then a single sink instance is
injected into both concrete orchestration owners.  Add `data/logs/` to
`.gitignore` and document the setting in `.env.example`.

## Compatibility And Failure Behavior

HTTP request/response schemas and typed domain error mappings do not change.
Fake workflows in tests receive the new explicit invocation context.  No test
performs a network call.

Rollback removes the injected sink/context and callbacks; RAG and Agent answer
behavior remains otherwise unchanged.  Existing generated log files are
runtime data and are not deleted by rollback.
